"""Common types for signal sources. A source returns `Signal`s; collect.py stores them."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Signal:
    source: str                      # reddit_search | youtube | reddit_api | web_search
    url: str                         # normalised; the dedupe key
    title: str = ""
    text: str = ""
    community: str | None = None     # subreddit or YouTube channel
    published_at: datetime | None = None
    raw: dict = field(default_factory=dict)


@dataclass
class SourceStats:
    api_calls: int = 0
    results: int = 0
    failures: int = 0
    cost_dollars: float = 0.0
