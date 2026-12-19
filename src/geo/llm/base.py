"""Provider-neutral LLM interface + polite HTTP (pacing, retry with exponential backoff)."""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any

import requests

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class LLMResponse:
    text: str
    model_id: str
    citations: list[dict] = field(default_factory=list)  # [{url, title, domain}]
    grounded: bool = False
    raw: dict = field(default_factory=dict)


@dataclass
class CallStats:
    calls: int = 0
    retries: int = 0
    failures: int = 0


class LLMClient:
    """Base class. Subclasses implement `_generate` (and optionally `embed`)."""

    provider = "base"

    def __init__(self, spec: dict, api_key: str, defaults: dict | None = None):
        defaults = defaults or {}
        self.spec = spec
        self.id = spec.get("id") or spec["model"]
        self.model = spec["model"]
        self.api_key = api_key
        self.temperature = spec.get("temperature", defaults.get("temperature", 0.7))
        self.max_tokens = spec.get("max_output_tokens", defaults.get("max_output_tokens", 1200))
        self.min_interval = spec.get("min_seconds_between_calls", defaults.get("min_seconds_between_calls", 4))
        self.max_retries = spec.get("max_retries", defaults.get("max_retries", 5))
        self.backoff_base = spec.get("backoff_base_seconds", defaults.get("backoff_base_seconds", 2))
        self.max_wait = spec.get("max_retry_wait_seconds", defaults.get("max_retry_wait_seconds", 300))
        self.stats = CallStats()
        self._last_call = 0.0

    # Public API ----------------------------------------------------------
    def generate(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        grounding: bool = False,
        json_mode: bool = False,
    ) -> LLMResponse:
        return self._generate(
            prompt,
            system=system,
            temperature=self.temperature if temperature is None else temperature,
            max_tokens=max_tokens or self.max_tokens,
            grounding=grounding,
            json_mode=json_mode,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError(f"{self.provider} has no embeddings")

    def _generate(self, prompt: str, **kw: Any) -> LLMResponse:
        raise NotImplementedError

    # HTTP with pacing + backoff -------------------------------------------
    def _post(self, url: str, payload: dict, headers: dict, timeout: int = 120) -> dict:
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            self.stats.calls += 1
            try:
                resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
            except requests.RequestException as exc:
                status, body = None, str(exc)
            else:
                if resp.ok:
                    return resp.json()
                status, body = resp.status_code, resp.text[:2000]

            retryable = status is None or status in RETRY_STATUS
            if not retryable or attempt == self.max_retries:
                self.stats.failures += 1
                raise LLMError(f"{self.id}: HTTP {status}: {body[:300]}", status, body)

            delay = self.backoff_base * (2**attempt) + random.uniform(0, 1)
            retry_after = resp.headers.get("Retry-After") if status else None
            if retry_after and retry_after.replace(".", "", 1).isdigit():
                if float(retry_after) > self.max_wait:
                    # e.g. daily quota used up: waiting won't help within this run
                    self.stats.failures += 1
                    raise LLMError(f"{self.id}: HTTP {status}, retry after {retry_after}s (quota exhausted)", status, body)
                delay = max(delay, float(retry_after))
            delay = min(delay, self.max_wait)
            self.stats.retries += 1
            log.warning("%s: HTTP %s, retry %d/%d in %.1fs", self.id, status, attempt + 1, self.max_retries, delay)
            time.sleep(delay)
        raise AssertionError("unreachable")
