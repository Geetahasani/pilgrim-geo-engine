"""YouTube Data API v3: top-level comments on Indian hair-fall videos (official API, free quota).

Quota: search.list = 100 units, commentThreads.list = 1 unit/page. Default daily quota 10,000.
Each comment becomes a Signal with URL `https://www.youtube.com/watch?v=<video>&lc=<comment>`.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

from geo import config
from geo.sources.base import Signal, SourceStats
from geo.sources.search_api import parse_date

log = logging.getLogger(__name__)
API = "https://www.googleapis.com/youtube/v3"


class YouTubeSource:
    def __init__(self, cfg: dict, api_key: str):
        self.cfg = cfg
        self.key = api_key
        self.stats = SourceStats()
        self.quota_units = 0

    def _get(self, endpoint: str, params: dict, units: int) -> dict | None:
        for attempt in range(4):
            self.stats.api_calls += 1
            self.quota_units += units
            try:
                r = requests.get(f"{API}/{endpoint}", params={**params, "key": self.key}, timeout=30)
            except requests.RequestException as exc:
                status, body = None, str(exc)
            else:
                if r.ok:
                    return r.json()
                status, body = r.status_code, r.text[:300]
                if endpoint == "commentThreads" and status in (403, 404):
                    # normal: comments disabled / restricted on this video
                    log.info("youtube: comments unavailable for %s (HTTP %s), skipped", params.get("videoId"), status)
                    self.stats.skipped_videos = getattr(self.stats, "skipped_videos", 0) + 1
                    return None
            if status not in (None, 429, 500, 503) or attempt == 3:
                self.stats.failures += 1
                log.error("youtube %s: HTTP %s: %s", endpoint, status, body)
                return None
            time.sleep(2 * 2**attempt)
        return None

    def search_videos(self, term: str) -> list[dict]:
        since = datetime.now(timezone.utc) - timedelta(days=self.cfg.get("published_within_days", 365))
        data = self._get(
            "search",
            {
                "part": "snippet",
                "q": term,
                "type": "video",
                "maxResults": self.cfg.get("videos_per_term", 5),
                "regionCode": self.cfg.get("region_code", "IN"),
                "relevanceLanguage": self.cfg.get("relevance_language", "en"),
                "publishedAfter": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "order": "relevance",
            },
            units=100,
        )
        if not data:
            return []
        return [
            {"id": it["id"]["videoId"], "title": it["snippet"]["title"], "channel": it["snippet"]["channelTitle"]}
            for it in data.get("items", [])
            if it.get("id", {}).get("videoId")
        ]

    def comments(self, video: dict, term: str) -> list[Signal]:
        data = self._get(
            "commentThreads",
            {
                "part": "snippet",
                "videoId": video["id"],
                "maxResults": min(self.cfg.get("comments_per_video", 100), 100),
                "order": "relevance",
                "textFormat": "plainText",
            },
            units=1,
        )
        out = []
        for item in (data or {}).get("items", []):
            top = item["snippet"]["topLevelComment"]
            sn = top["snippet"]
            text = (sn.get("textDisplay") or "").strip()
            out.append(
                Signal(
                    source="youtube",
                    url=f"https://www.youtube.com/watch?v={video['id']}&lc={top['id']}",
                    title=text[:200],
                    text=text,
                    community=video["channel"],
                    published_at=parse_date(sn.get("publishedAt")),
                    raw={"video_id": video["id"], "video_title": video["title"], "likes": sn.get("likeCount"), "term": term},
                )
            )
        return out

    def fetch(self) -> list[Signal]:
        seen_videos: set[str] = set()
        signals: list[Signal] = []
        for term in self.cfg.get("search_terms", []):
            videos = [v for v in self.search_videos(term) if v["id"] not in seen_videos]
            n_before = len(signals)
            for v in videos:
                seen_videos.add(v["id"])
                signals.extend(self.comments(v, term))
            log.info("youtube %r: %d videos, %d comments", term, len(videos), len(signals) - n_before)
        self.stats.results = len(signals)
        return signals


def get_source(cfg: dict) -> YouTubeSource | None:
    if not cfg or not cfg.get("enabled", True):
        return None
    key = config.env(cfg.get("api_key_env", "YOUTUBE_API_KEY"))
    if not key:
        log.warning("youtube: %s not set, source skipped", cfg.get("api_key_env", "YOUTUBE_API_KEY"))
        return None
    return YouTubeSource(cfg, key)
