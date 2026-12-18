"""OpenAI-compatible chat completions: Groq, Mistral, OpenAI, Perplexity."""
from __future__ import annotations

from urllib.parse import urlparse

from geo.llm.base import LLMClient, LLMError, LLMResponse

DEFAULT_BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "openai": "https://api.openai.com/v1",
    "perplexity": "https://api.perplexity.ai",
}


class OpenAICompatClient(LLMClient):
    provider = "openai_compatible"

    def __init__(self, spec, api_key, defaults=None):
        super().__init__(spec, api_key, defaults)
        self.provider = spec.get("provider", self.provider)
        self.base_url = (spec.get("base_url") or DEFAULT_BASE_URLS.get(self.provider, "")).rstrip("/")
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
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        data = self._post(f"{self.base_url}/chat/completions", payload, headers)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{self.id}: no choices in response")
        text = choices[0].get("message", {}).get("content") or ""

        # Perplexity returns `citations` (list of URLs) or `search_results`; others return none.
        citations = []
        for item in data.get("search_results") or data.get("citations") or []:
            url = item if isinstance(item, str) else item.get("url")
            if url:
                title = "" if isinstance(item, str) else item.get("title", "")
                citations.append({"url": url, "title": title, "domain": urlparse(url).netloc.lower()})
        return LLMResponse(
            text=text,
            model_id=self.id,
            citations=citations,
            grounded=bool(citations),
            raw={"finish_reason": choices[0].get("finish_reason"), "usage": data.get("usage")},
        )
