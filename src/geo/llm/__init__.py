"""Model registry: builds clients from config/models.yaml, skipping models without keys."""
from __future__ import annotations

import logging

from geo import config
from geo.llm.base import LLMClient, LLMError, LLMResponse
from geo.llm.exa import ExaAnswerClient
from geo.llm.gemini import GeminiClient
from geo.llm.openai_compat import OpenAICompatClient

log = logging.getLogger(__name__)

__all__ = ["LLMClient", "LLMError", "LLMResponse", "build_client", "measured_models", "utility_llm", "embedder"]

_PROVIDERS = {
    "gemini": GeminiClient,
    "exa": ExaAnswerClient,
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


def utility_llms(strong: bool = False) -> list[LLMClient]:
    """Primary utility LLM, then its fallback (if configured and keyed).

    strong=True uses `utility.llm_strong` (slower, better) as primary, for one-off calls like naming groups.
    """
    cfg = config.models()
    util = cfg["utility"]["llm_strong" if strong and "llm_strong" in cfg["utility"] else "llm"]
    defaults = {**cfg.get("defaults", {}), "temperature": 0.2, "max_output_tokens": 8000}
    clients = []
    primary = build_client({"id": f"utility-{util['model']}", **util}, defaults)
    if primary:
        clients.append(primary)
    spec = _model_spec(util.get("fallback", "")) if util.get("fallback") else None
    if spec:
        # utility calls never use the measured model's search tool or its slow pacing
        fb_spec = {k: v for k, v in spec.items() if k not in ("tools", "min_seconds_between_calls", "max_output_tokens")}
        fb = build_client({**fb_spec, "id": f"utility-{spec['model']}"}, defaults)
        if fb:
            clients.append(fb)
    return clients


def parse_json(text: str, key: str | None = None):
    """Parse a JSON object from an LLM reply.

    Tolerates ``` fences, leading prose, and the list shapes models sometimes return instead of
    the requested object: `[{"groups": [...]}]`, `[{"groups": [...]}, {"groups": [...]}]`
    (merged) or a bare list of items (wrapped as {key: items}).
    """
    import json

    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0].strip()
    try:
        data = json.loads(t)
    except ValueError:
        # Extract every top-level JSON value (models sometimes emit `{...}\n{...}` or add prose).
        decoder, values, i = json.JSONDecoder(), [], 0
        while i < len(t):
            if t[i] in "{[":
                try:
                    value, end = decoder.raw_decode(t, i)
                except ValueError:
                    i += 1
                    continue
                values.append(value)
                i = end
            else:
                i += 1
        if not values:
            raise ValueError(f"no JSON in reply: {text[:200]!r}")
        flat = []
        for v in values:
            flat.extend(v if isinstance(v, list) else [v])
        data = flat[0] if len(flat) == 1 else flat
    if isinstance(data, list):
        dicts = [d for d in data if isinstance(d, dict)]
        if key and dicts and all(key in d for d in dicts):
            merged = []
            for d in dicts:
                merged.extend(d.get(key) or [])
            return {key: merged}
        if key:
            return {key: data}
        if len(dicts) == 1:
            return dicts[0]
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object, got {type(data).__name__}")
    return data


def generate_json(
    prompt: str,
    clients: list[LLMClient] | None = None,
    temperature: float = 0.2,
    max_tokens: int | None = None,
    key: str | None = None,
    strong: bool = False,
):
    """Ask for JSON; on API or parse failure try once more, then the next client. Raises if all fail."""
    clients = clients if clients is not None else utility_llms(strong)
    if not clients:
        raise LLMError("no utility LLM available (set GEMINI_API_KEY or GROQ_API_KEY)")
    last: Exception | None = None
    for client in clients:
        for attempt in range(2):
            try:
                resp = client.generate(prompt, json_mode=True, temperature=temperature, max_tokens=max_tokens)
                return parse_json(resp.text, key)
            except (LLMError, ValueError) as exc:
                last = exc
                log.warning("%s: JSON call failed (attempt %d): %s", client.id, attempt + 1, str(exc)[:200])
    raise LLMError(f"all utility LLMs failed: {last}")
