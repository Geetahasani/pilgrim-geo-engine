"""Google Gemini (AI Studio) via REST: generation, optional Google Search grounding, embeddings."""
from __future__ import annotations

import logging
from urllib.parse import urlparse

from geo.llm.base import LLMClient, LLMError, LLMResponse

log = logging.getLogger(__name__)
BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiClient(LLMClient):
    provider = "gemini"
    # Set after the first refused grounded call, so the rest of the run doesn't burn
    # retries on every request (the free tier currently refuses grounding with 429).
    grounding_disabled_reason: str | None = None

    def _headers(self) -> dict:
        return {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

    def _generate(self, prompt, system=None, temperature=0.7, max_tokens=1200, grounding=False, json_mode=False):
        payload: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode and not grounding:  # JSON mode can't be combined with tools
            payload["generationConfig"]["responseMimeType"] = "application/json"
        if grounding and self.grounding_disabled_reason:
            resp = self._parse(self._post(f"{BASE}/models/{self.model}:generateContent", payload, self._headers()), grounded=False)
            resp.raw["grounding_error"] = self.grounding_disabled_reason
            return resp
        if grounding:
            payload["tools"] = [{"google_search": {}}]

        url = f"{BASE}/models/{self.model}:generateContent"
        try:
            data = self._post(url, payload, self._headers())
        except LLMError as exc:
            # Free tier may refuse grounding (403/400) or its quota may run out (429).
            # Fall back to an ungrounded answer so the run continues; caller sees grounded=False.
            if grounding and exc.status in (400, 403, 429):
                log.warning("%s: grounding refused (HTTP %s); ungrounded for the rest of this run", self.id, exc.status)
                self.grounding_disabled_reason = f"HTTP {exc.status}: {exc.body[:300]}"
                payload.pop("tools")
                data = self._post(url, payload, self._headers())
                resp = self._parse(data, grounded=False)
                resp.raw["grounding_error"] = f"HTTP {exc.status}: {exc.body[:500]}"
                return resp
            raise
        return self._parse(data, grounded=grounding)

    def _parse(self, data: dict, grounded: bool) -> LLMResponse:
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError(f"{self.id}: no candidates (promptFeedback={data.get('promptFeedback')})")
        cand = candidates[0]
        text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
        citations = []
        meta = cand.get("groundingMetadata") or {}
        for chunk in meta.get("groundingChunks", []):
            web = chunk.get("web") or {}
            uri = web.get("uri")
            if not uri:
                continue
            title = web.get("title") or ""
            # Grounding URIs are Google redirect links; `title` is usually the source domain.
            domain = title if "." in title and " " not in title else urlparse(uri).netloc
            citations.append({"url": uri, "title": title, "domain": domain.lower()})
        has_grounding = grounded and bool(meta)
        return LLMResponse(
            text=text,
            model_id=self.id,
            citations=citations,
            grounded=has_grounding,
            raw={
                "finishReason": cand.get("finishReason"),
                "webSearchQueries": meta.get("webSearchQueries"),
                "usage": data.get("usageMetadata"),
            },
        )

    def embed(self, texts: list[str], task_type: str = "CLUSTERING") -> list[list[float]]:
        """Batch embeddings (up to 100 texts per request)."""
        out: list[list[float]] = []
        dims = self.spec.get("output_dimensionality")
        url = f"{BASE}/models/{self.model}:batchEmbedContents"
        for i in range(0, len(texts), 100):
            batch = texts[i : i + 100]
            payload = {
                "requests": [
                    {
                        "model": f"models/{self.model}",
                        "content": {"parts": [{"text": t}]},
                        "taskType": task_type,
                        **({"outputDimensionality": dims} if dims else {}),
                    }
                    for t in batch
                ]
            }
            data = self._post(url, payload, self._headers())
            out.extend(e["values"] for e in data["embeddings"])
        return out
