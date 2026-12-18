"""One grounded Gemini call to check whether Google Search grounding works on our free-tier key.

    python scripts/check_grounding.py

Prints whether the answer was grounded, the search queries Gemini ran and the cited domains.
Exit code 0 = grounded, 1 = answered but ungrounded (fallback), 2 = error / no key.
"""
from __future__ import annotations

import logging
import sys

from geo import config
from geo.llm import build_client
from geo.llm.base import LLMError

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def main() -> int:
    # Uses the Gemini entry regardless of its `grounding` flag: this script exists to test it.
    spec = next(m for m in config.models()["models"] if m.get("provider") == "gemini")
    client = build_client(spec, {**config.models().get("defaults", {}), "max_retries": 2})
    if client is None:
        print(f"No key: set {spec['api_key_env']} in .env (free at https://aistudio.google.com/app/apikey)")
        return 2

    prompt = config.prompt_template().format(question="What is the best shampoo for hair fall in India?")
    print(f"model={client.model}  prompt={prompt!r}\n")
    try:
        resp = client.generate(prompt, grounding=True)
    except LLMError as exc:
        print(f"ERROR: {exc}")
        return 2

    print(f"grounded:        {resp.grounded}")
    if "grounding_error" in resp.raw:
        print(f"grounding_error: {resp.raw['grounding_error'][:300]}")
    print(f"search queries:  {resp.raw.get('webSearchQueries')}")
    print(f"citations ({len(resp.citations)}):")
    for c in resp.citations:
        print(f"  - {c['domain']}  {c['url'][:90]}")
    print(f"\nanswer (first 600 chars):\n{resp.text[:600]}")
    return 0 if resp.grounded else 1


if __name__ == "__main__":
    sys.exit(main())
