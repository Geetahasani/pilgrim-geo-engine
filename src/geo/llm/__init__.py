"""Model registry: builds clients from config/models.yaml, skipping models without keys."""
from __future__ import annotations

import logging

from geo import config
from geo.llm.base import LLMClient, LLMError, LLMResponse
from geo.llm.gemini import GeminiClient
from geo.llm.openai_compat import OpenAICompatClient

log = logging.getLogger(__name__)

__all__ = ["LLMClient", "LLMError", "LLMResponse", "build_client", "measured_models", "utility_llm", "embedder"]

_PROVIDERS = {
    "gemini": GeminiClient,
    "groq": OpenAICompatClient,
    "mistral": OpenAICompatClient,
    "openai": OpenAICompatClient,
    "perplexity": OpenAICompatClient,
    "openai_compatible": OpenAICompatClient,
}


def build_client(spec: dict, defaults: dict | None = None) -> LLMClient | None:
    """Return a client, or None (with a log line) if the provider is unknown or its key is missing."""
    cls = _PROVIDERS.get(spec.get("provider", ""))
    label = spec.get("id") or spec.get("model")
    if cls is None:
        log.error("model %s: unknown provider %r, skipped", label, spec.get("provider"))
        return None
    key = config.env(spec.get("api_key_env"))
    if not key:
        log.info("model %s: %s not set, skipped", label, spec.get("api_key_env"))
        return None
    return cls(spec, key, defaults)


def measured_models() -> list[LLMClient]:
    """Enabled models from the registry that have an API key."""
    cfg = config.models()
    defaults = cfg.get("defaults", {})
    clients = []
    for spec in cfg.get("models", []):
        if not spec.get("enabled", True):
            log.info("model %s: disabled in config", spec.get("id"))
            continue
        client = build_client(spec, defaults)
        if client:
            clients.append(client)
    return clients


def _model_spec(model_id: str) -> dict | None:
    return next((m for m in config.models().get("models", []) if m.get("id") == model_id), None)


def utility_llm() -> LLMClient | None:
    """LLM for filtering / naming / drafting. Tries the primary, then the fallback model id."""
    cfg = config.models()
    util = cfg["utility"]["llm"]
    defaults = {**cfg.get("defaults", {}), "temperature": 0.2, "max_output_tokens": 4000}
    client = build_client({"id": f"utility-{util['model']}", **util}, defaults)
    if client is None and util.get("fallback"):
        spec = _model_spec(util["fallback"])
        client = build_client(spec, defaults) if spec else None
    return client


def embedder() -> LLMClient | None:
    """Gemini embedding client, or None (caller falls back to local sentence-transformers)."""
    emb = config.models()["utility"]["embeddings"]
    return build_client({"id": f"embed-{emb['model']}", **emb}, {"min_seconds_between_calls": 1})
