"""OpenAI-compatible chat completions: Groq, Mistral, OpenAI, Perplexity.

Sources:
- Groq built-in `browser_search` (spec `tools: [browser_search]`): `message.executed_tools` lists each
  search and each page opened. Opened pages are the citations (kind "opened").
- Perplexity: top-level `citations` / `search_results` (kind "opened").
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from geo.llm.base import LLMClient, LLMError, LLMResponse

DEFAULT_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "openai": "https://api.openai.com/v1",
    "perplexity": "https://api.perplexity.ai",
}
# gpt-oss browser citations look like 【9†L140-L167】 or 【0†Title†domain.com】
_MARKER_RE = re.compile(r"【[^】]*】")


def _domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def parse_executed_tools(executed: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return (opened pages, search results) as [{url, title, domain}] lists, de-duplicated by URL."""
    opened, searched, seen_o, seen_s = [], [], set(), set()
    for tool in executed or []:
        kind = tool.get("type") or tool.get("name") or ""
        results = (tool.get("search_results") or {}).get("results") or []
        for res in results:
            url = res.get("url")
            if not url or not url.startswith("http"):
                continue
            item = {"url": url, "title": res.get("title") or "", "domain": _domain(url)}
            if kind.endswith("open"):  # browser.open
                if url not in seen_o:
                    seen_o.add(url)
                    opened.append(item)
            elif url not in seen_s:
                seen_s.add(url)
                searched.append(item)
    return opened, searched


class OpenAICompatClient(LLMClient):
    provider = "openai_compatible"

    def __init__(self, spec, api_key, defaults=None):
        super().__init__(spec, api_key, defaults)
        self.provider = spec.get("provider", self.provider)
        self.base_url = (spec.get("base_url") or DEFAULT_BASE_URLS.get(self.provider, "")).rstrip("/")
        self.tools = [t for t in (spec.get("tools") or []) if t]
        if not self.base_url:
            raise ValueError(f"{self.id}: base_url required for provider {self.provider}")

    def _generate(self, prompt, system=None, temperature=0.7, max_tokens=1200, grounding=False, json_mode=False):
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.spec.get("reasoning_effort"):
            payload["reasoning_effort"] = self.spec["reasoning_effort"]
        if self.tools and not json_mode:
            payload["tools"] = [{"type": t} for t in self.tools]
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        data = self._post(f"{self.base_url}/chat/completions", payload, headers, timeout=240)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{self.id}: no choices in response")
        message = choices[0].get("message", {})
        text = _MARKER_RE.sub("", message.get("content") or "").strip()

        citations: list[dict] = []
        searched: list[dict] = []
        if message.get("executed_tools"):
            citations, searched = parse_executed_tools(message["executed_tools"])
        else:  # Perplexity-style
            for item in data.get("search_results") or data.get("citations") or []:
                url = item if isinstance(item, str) else item.get("url")
                if url:
                    title = "" if isinstance(item, str) else item.get("title", "")
                    citations.append({"url": url, "title": title, "domain": _domain(url)})
        return LLMResponse(
            text=text,
            model_id=self.id,
            citations=citations,
            grounded=bool(citations or searched),
            raw={
                "finish_reason": choices[0].get("finish_reason"),
                "usage": data.get("usage"),
                "search_results": searched[:50],
                "tool_calls": len(message.get("executed_tools") or []),
            },
        )
