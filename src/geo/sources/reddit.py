"""Reddit helpers + a stub for the official Reddit API.

We don't call Reddit directly (public .json returns 403 and new API access is closed,
see BUILD_LOG). Reddit threads are discovered through a search API instead. If official
API access becomes available, implement `RedditAPISource.fetch` and enable it in sources.yaml.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

_THREAD_RE = re.compile(r"^/r/([^/]+)/comments/([a-z0-9]+)(?:/([^/]*))?", re.I)


def normalize_reddit_url(url: str) -> str | None:
    """Canonical thread URL `https://www.reddit.com/r/<sub>/comments/<id>/<slug>/`, or None if not a thread.

    old./np./m./no-www variants and query strings, comment permalinks and trailing parts
    all map to the same thread URL, so the same thread is never stored twice.
    """
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower().split(":")[0]
    if not (host == "reddit.com" or host.endswith(".reddit.com")):
        return None
    m = _THREAD_RE.match(parsed.path)
    if not m:
        return None
    sub, post_id, slug = m.group(1), m.group(2).lower(), (m.group(3) or "")
    slug = f"{slug}/" if slug else ""
    return f"https://www.reddit.com/r/{sub}/comments/{post_id}/{slug}"


def subreddit_of(url: str) -> str | None:
    m = _THREAD_RE.match(urlparse(url).path)
    return m.group(1) if m else None


class RedditAPISource:
    """Placeholder for official Reddit API access (OAuth app). Disabled by default."""

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def fetch(self, run_id: int):  # pragma: no cover - stub
        raise NotImplementedError("Official Reddit API access is not available; see BUILD_LOG.")
