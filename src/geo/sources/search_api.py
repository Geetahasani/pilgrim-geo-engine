"""Search API providers (swappable via config/sources.yaml `search.provider`).

- exa:    own web index, returns Reddit threads with publishedDate. Default.
- tavily: returns no reddit.com results (tested 2026-12-19); kept for other forums.
Each provider: `search(query, max_results, include_domains, since) -> list[Signal]`.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

from geo import config
from geo.sources.base import Signal, SourceStats

log = logging.getLogger(__name__)


def parse_date(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class SearchProvider:
    name = "base"

    def __init__(self, cfg: dict, api_key: str):
        self.cfg = cfg
        self.api_key = api_key
        self.stats = SourceStats()
        self.min_interval = cfg.get("min_seconds_between_calls", 1.0)
        self._last = 0.0

    def _post(self, url: str, payload: dict, headers: dict, retries: int = 3) -> dict | None:
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.stats.api_calls += 1
            try:
                r = requests.post(url, json=payload, headers=headers, timeout=60)
            except requests.RequestException as exc:
                status, body = None, str(exc)
            else:
                if r.ok:
                    return r.json()
                status, body = r.status_code, r.text[:300]
            if status not in (None, 429, 500, 502, 503, 504) or attempt == retries:
                self.stats.failures += 1
                log.error("%s: HTTP %s: %s", self.name, status, body)
                return None
            delay = 2 * 2**attempt
            log.warning("%s: HTTP %s, retry in %ss", self.name, status, delay)
            time.sleep(delay)
        return None

    def search(self, query: str, max_results: int, include_domains: list[str], since: datetime | None) -> list[Signal]:
        raise NotImplementedError


class ExaProvider(SearchProvider):
    name = "exa"

    def search(self, query, max_results, include_domains, since):
        payload = {
            "query": query,
            "type": self.cfg.get("exa_type", "auto"),
            "numResults": max_results,
            "includeDomains": include_domains or None,
            "startPublishedDate": since.strftime("%Y-%m-%dT%H:%M:%S.000Z") if since else None,
        }
        max_chars = self.cfg.get("max_text_chars", 0)
        if max_chars:
            payload["contents"] = {"text": {"maxCharacters": max_chars}}
        payload = {k: v for k, v in payload.items() if v is not None}
        data = self._post("https://api.exa.ai/search", payload, {"x-api-key": self.api_key, "Content-Type": "application/json"})
        if not data:
            return []
        cost = (data.get("costDollars") or {}).get("total")
        if cost:
            self.stats.cost_dollars += float(cost)
        out = []
        for r in data.get("results", []):
            out.append(
                Signal(
                    source="web_search",
                    url=r.get("url", ""),
                    title=r.get("title") or "",
                    text=r.get("text") or "",
                    published_at=parse_date(r.get("publishedDate")),
                    raw={"provider": "exa", "query": query, "author": r.get("author"), "score": r.get("score")},
                )
            )
        self.stats.results += len(out)
        return out


class TavilyProvider(SearchProvider):
    name = "tavily"

    def search(self, query, max_results, include_domains, since):
        payload = {
            "query": query,
            "max_results": min(max_results, 20),
            "search_depth": self.cfg.get("search_depth", "basic"),
            "include_domains": include_domains or None,
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        data = self._post("https://api.tavily.com/search", payload, {"Authorization": f"Bearer {self.api_key}"})
        if not data:
            return []
        out = [
            Signal(
                source="web_search",
                url=r.get("url", ""),
                title=r.get("title") or "",
                text=r.get("content") or "",
                published_at=parse_date(r.get("published_date")),
                raw={"provider": "tavily", "query": query, "score": r.get("score")},
            )
            for r in data.get("results", [])
        ]
        self.stats.results += len(out)
        return out


PROVIDERS = {"exa": (ExaProvider, "EXA_API_KEY"), "tavily": (TavilyProvider, "TAVILY_API_KEY")}


def get_provider(cfg: dict) -> SearchProvider | None:
    name = cfg.get("provider", "exa")
    if name not in PROVIDERS:
        log.error("search: unknown provider %r", name)
        return None
    cls, default_env = PROVIDERS[name]
    key = config.env(cfg.get("api_key_env") or default_env)
    if not key:
        log.warning("search: %s not set, search source skipped", cfg.get("api_key_env") or default_env)
        return None
    return cls(cfg, key)


def since_from_cfg(cfg: dict) -> datetime | None:
    days = cfg.get("published_within_days")
    return datetime.now(timezone.utc) - timedelta(days=days) if days else None
