"""URL normalisation so the same page found via different URL variants is stored once."""
from __future__ import annotations

from urllib.parse import urlparse

from geo.sources.reddit import normalize_reddit_url


def base_domain(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    for prefix in ("www.", "m.", "amp."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host


def normalize_url(url: str) -> str | None:
    """Canonical form: https, host without www./m., no query/fragment, no trailing slash.

    Reddit threads use their own canonical thread URL. Returns None for non-http URLs.
    """
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    if base_domain(url) == "reddit.com":
        return normalize_reddit_url(url)
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return f"https://{base_domain(url)}{path}"
