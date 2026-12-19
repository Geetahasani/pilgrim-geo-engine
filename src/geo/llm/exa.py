"""Exa /answer: a search-backed answer engine (like Perplexity) that returns the pages it used as citations.

Cost ~$0.005 per call (tested 2026-12-19), so a full share-of-voice run (75 calls) is ~$0.38.
Citations are stored with kind "opened" (real sources behind the answer).
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from geo.llm.base import LLMClient, LLMError, LLMResponse

_REF_RE = re.compile(r"\s*\[\d+\](?:\[\d+\])*")  # [1][2] reference markers


class ExaAnswerClient(LLMClient):
    provider = "exa"

    def _generate(self, prompt, system=None, temperature=0.7, max_tokens=1200, grounding=False, json_mode=False):
        data = self._post(
            "https://api.exa.ai/answer",
            {"query": prompt, "text": False},
            {"x-api-key": self.api_key, "Content-Type": "application/json"},
        )
        answer = data.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise LLMError(f"{self.id}: empty answer")
        citations = []
        for c in data.get("citations") or []:
            url = c.get("url")
            if url:
                host = urlparse(url).netloc.lower()
                citations.append({"url": url, "title": c.get("title") or "", "domain": host[4:] if host.startswith("www.") else host})
        return LLMResponse(
            text=_REF_RE.sub("", answer).strip(),
            model_id=self.id,
            citations=citations,
            grounded=bool(citations),
            raw={"cost": (data.get("costDollars") or {}).get("total"), "request_id": data.get("requestId")},
        )
