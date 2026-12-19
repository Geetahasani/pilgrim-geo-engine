"""Alias-aware brand detection in AI answers.

1. Unambiguous aliases ("Mamaearth", "The Derma Co", "Plum Goodness") match case-insensitively on word boundaries.
2. Ambiguous aliases ("Plum", "WOW", "Minimalist") count only with a product context word within ±30 chars
   ("Plum shampoo", "WOW onion oil"). A bare hit with no context is sent to an LLM check, if available.
3. A brand's own domain in the text (e.g. "mamaearth.in") counts as a mention.
Position = order in which brands first appear in the answer (1 = named first).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from geo import config
from geo.llm import LLMError, generate_json

log = logging.getLogger(__name__)
CONTEXT_WINDOW = 30
URL_RE = re.compile(r"https?://[^\s)\]>\"'|]+|\b(?:[a-z0-9-]+\.)+(?:com|in|co|org|net|io)(?:/[^\s)\]>\"'|]*)?", re.I)


@dataclass
class Mention:
    brand: str
    mentioned: bool
    position: int | None
    method: str | None  # regex | regex+context | llm_verified | domain


def _alias_re(alias: str) -> re.Pattern:
    # word boundaries that also work for aliases ending in "." or "'s"
    return re.compile(rf"(?<![\w]){re.escape(alias)}(?![\w])", re.I)


def _compile(brands: list[dict]) -> list[dict]:
    out = []
    for b in brands:
        out.append({
            "name": b["name"],
            "strong": [_alias_re(a) for a in b.get("aliases", [])],
            "weak": [_alias_re(a) for a in b.get("ambiguous_aliases", [])],
            "context": [c.lower() for c in b.get("context_words", [])],
            "domains": [d.lower() for d in b.get("domains", [])],
        })
    return out


def _has_context(text: str, start: int, end: int, words: list[str]) -> bool:
    window = text[max(0, start - CONTEXT_WINDOW) : end + CONTEXT_WINDOW].lower()
    return any(w in window for w in words)


def detect(text: str, brands: list[dict] | None = None, verify=None) -> dict[str, Mention]:
    """Return {brand: Mention}. `verify(brand, snippet) -> bool` resolves ambiguous bare hits (None = reject)."""
    compiled = _compile(brands if brands is not None else config.brands())
    first_pos: dict[str, int] = {}
    method: dict[str, str] = {}
    for b in compiled:
        name = b["name"]
        hits = []
        for rx in b["strong"]:
            hits += [(m.start(), "regex") for m in rx.finditer(text)]
        for d in b["domains"]:
            hits += [(m.start(), "domain") for m in re.finditer(re.escape(d), text, re.I)]
        ambiguous = []
        for rx in b["weak"]:
            for m in rx.finditer(text):
                if _has_context(text, m.start(), m.end(), b["context"]):
                    hits.append((m.start(), "regex+context"))
                else:
                    ambiguous.append(m)
        if not hits and ambiguous and verify is not None:
            m = ambiguous[0]
            snippet = text[max(0, m.start() - 150) : m.end() + 150]
            if verify(name, snippet):
                hits.append((m.start(), "llm_verified"))
        if hits:
            pos, how = min(hits)
            first_pos[name], method[name] = pos, how
    order = sorted(first_pos, key=first_pos.get)
    return {
        b["name"]: Mention(
            brand=b["name"],
            mentioned=b["name"] in first_pos,
            position=order.index(b["name"]) + 1 if b["name"] in first_pos else None,
            method=method.get(b["name"]),
        )
        for b in compiled
    }


def llm_verifier():
    """Ask the utility LLM whether a bare ambiguous word refers to the brand. Cached per (brand, snippet)."""
    cache: dict[tuple[str, str], bool] = {}

    def verify(brand: str, snippet: str) -> bool:
        key = (brand, snippet)
        if key not in cache:
            prompt = (
                f'In this passage from an answer about hair care products, does the word refer to the brand "{brand}" '
                f'(a cosmetics brand), not an ordinary word?\n\nPassage: """{snippet}"""\n\n'
                'Return JSON only: {"is_brand": true} or {"is_brand": false}'
            )
            try:
                cache[key] = bool(generate_json(prompt, temperature=0, max_tokens=50).get("is_brand"))
            except LLMError as exc:
                log.warning("brand verify failed (%s); treating as not a mention", exc)
                cache[key] = False
        return cache[key]

    return verify


def urls_named_in_text(text: str) -> list[dict]:
    """URLs / bare domains written in an answer (for models without a search tool): kind 'named_in_answer'."""
    out, seen = [], set()
    for m in URL_RE.finditer(text):
        raw = m.group(0).rstrip(".,;:")
        url = raw if raw.lower().startswith("http") else f"https://{raw}"
        host = urlparse(url).netloc.lower()
        host = host[4:] if host.startswith("www.") else host
        if not host or "." not in host or url in seen:
            continue
        seen.add(url)
        out.append({"url": url, "title": "", "domain": host})
    return out
