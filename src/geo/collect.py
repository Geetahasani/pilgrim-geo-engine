"""Step 1: collect signals (Reddit threads via search API; YouTube later) and label them.

Idempotent: signals.url is UNIQUE. A URL seen before only gets `last_seen_run_id` updated
(and a real date if we previously had to estimate one), so re-runs add only new threads.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from geo import config
from geo.db import DB, to_json
from geo.llm import LLMError, utility_llm
from geo.sources.base import Signal
from geo.sources.reddit import normalize_reddit_url, subreddit_of
from geo.sources.search_api import get_provider, since_from_cfg

log = logging.getLogger(__name__)

SIGNAL_TYPES = {"question", "pain_point", "recommendation", "other"}
_QUESTION_START = re.compile(
    r"^(how|what|which|why|is|are|does|do|can|should|will|has|any|anyone|need|help|suggest)\b", re.I
)
_RECO_WORDS = ("recommend", "review", "worked for me", "holy grail", "my experience", "results after")


# ---- search source ------------------------------------------------------
def build_queries(cfg: dict) -> list[str]:
    queries = list(cfg.get("queries", []))
    sub_q = cfg.get("subreddit_query")
    if sub_q:
        queries += [f"r/{sub} {sub_q}" for sub in cfg.get("subreddits", [])]
    return queries


def search_reddit(stats: dict) -> list[Signal]:
    cfg = config.sources()["search"]
    provider = get_provider(cfg)
    if provider is None:
        stats["search_skipped"] = "no provider/key"
        return []
    since = since_from_cfg(cfg)
    found: dict[str, Signal] = {}
    non_thread = 0
    for q in build_queries(cfg):
        results = provider.search(q, cfg.get("max_results_per_query", 20), ["reddit.com"], since)
        kept = 0
        for s in results:
            url = normalize_reddit_url(s.url)
            if not url:
                non_thread += 1
                continue
            s.url, s.source, s.community = url, "reddit_search", subreddit_of(url)
            s.title = re.sub(r"\s*:\s*r/\w+\s*$", "", s.title).strip()  # drop " : r/sub" suffix
            if url not in found:
                found[url] = s
                kept += 1
        log.info("search %r: %d results, %d new threads this run", q, len(results), kept)
    stats.update(
        search_provider=provider.name,
        search_api_calls=provider.stats.api_calls,
        search_failures=provider.stats.failures,
        search_results=provider.stats.results,
        search_non_thread_urls=non_thread,
        search_cost_dollars=round(provider.stats.cost_dollars, 4),
    )
    return list(found.values())


# ---- filter + store -----------------------------------------------------
def is_relevant(s: Signal, filt: dict) -> bool:
    blob = f"{s.title} {s.text}".lower()
    if len(blob.strip()) < filt.get("min_chars", 25):
        return False
    return any(k in blob for k in filt.get("keywords", []))


def store(db: DB, run_id: int, signals: list[Signal], run_started: datetime) -> tuple[int, int]:
    """Insert new signals; for known URLs just mark them seen again. Returns (new, duplicates)."""
    new = dupes = 0
    first_seen = run_started.isoformat(timespec="seconds")
    for s in signals:
        estimated = s.published_at is None
        published = first_seen if estimated else s.published_at.isoformat(timespec="seconds")
        row = db.execute(
            """INSERT INTO signals (source, url, title, text, community, published_at, date_estimated,
                                    first_seen_run_id, last_seen_run_id, raw_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (url) DO NOTHING
               RETURNING id""",
            (s.source, s.url, s.title, s.text, s.community, published, estimated, run_id, run_id, to_json(s.raw)),
        ).fetchone()
        if row is not None:
            new += 1
            continue
        dupes += 1
        db.execute(
            """UPDATE signals SET last_seen_run_id = ?,
                   published_at = CASE WHEN date_estimated AND ? THEN ? ELSE published_at END,
                   date_estimated = CASE WHEN date_estimated AND ? THEN FALSE ELSE date_estimated END
               WHERE url = ?""",
            (run_id, not estimated, published, not estimated, s.url),
        )
    db.commit()
    return new, dupes


# ---- labelling ------------------------------------------------------------
def heuristic_type(title: str, text: str) -> str:
    t = title.strip()
    if "?" in t or _QUESTION_START.match(t):
        return "question"
    if any(w in f"{title} {text}".lower() for w in _RECO_WORDS):
        return "recommendation"
    return "pain_point"


_LABEL_PROMPT = """You label online posts about hair fall and hair growth.
For each post choose exactly one type:
- question: asks for advice, a recommendation or information
- pain_point: describes a hair problem or frustration without directly asking
- recommendation: recommends, reviews or reports results of a product or remedy
- other: not about hair fall/growth/scalp care, ads, news, memes
Return JSON: {{"labels": [{{"i": 0, "type": "question"}}, ...]}} with one entry per post.

Posts:
{posts}"""


def llm_labels(client, batch: list[dict]) -> dict[int, str]:
    posts = "\n".join(
        f"[{i}] title: {r['title'][:200]} | text: {(r['text'] or '')[:300].replace(chr(10), ' ')}"
        for i, r in enumerate(batch)
    )
    resp = client.generate(_LABEL_PROMPT.format(posts=posts), json_mode=True, temperature=0)
    text = resp.text.strip().removeprefix("```json").removesuffix("```").strip()
    data = json.loads(text)
    return {
        int(x["i"]): x["type"]
        for x in data.get("labels", [])
        if x.get("type") in SIGNAL_TYPES and 0 <= int(x.get("i", -1)) < len(batch)
    }


def label_signals(db: DB, batch_size: int = 25) -> dict:
    rows = db.query("SELECT id, title, text FROM signals WHERE signal_type IS NULL ORDER BY id")
    if not rows:
        return {"labelled_llm": 0, "labelled_heuristic": 0}
    client = utility_llm()
    by_llm = by_rule = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        labels: dict[int, str] = {}
        if client:
            try:
                labels = llm_labels(client, batch)
            except (LLMError, ValueError, KeyError, TypeError) as exc:
                log.warning("label batch %d: LLM failed (%s), using heuristic", i // batch_size, exc)
        for j, r in enumerate(batch):
            label = labels.get(j)
            if label:
                by_llm += 1
            else:
                label = heuristic_type(r["title"] or "", r["text"] or "")
                by_rule += 1
            db.execute("UPDATE signals SET signal_type = ? WHERE id = ?", (label, r["id"]))
        db.commit()
    counts = {r["signal_type"]: r["n"] for r in db.query("SELECT signal_type, COUNT(*) AS n FROM signals GROUP BY signal_type")}
    return {"labelled_llm": by_llm, "labelled_heuristic": by_rule, "signal_types_total": counts}


# ---- step entry point ---------------------------------------------------------
def run(db: DB, run_id: int) -> dict:
    started = datetime.now(timezone.utc)
    stats: dict = {}
    signals = search_reddit(stats)
    # YouTube source is added after the must-have pipeline works (see BUILD_LOG priority).

    filt = config.sources().get("filter", {})
    relevant = [s for s in signals if is_relevant(s, filt)]
    stats["off_topic_dropped"] = len(signals) - len(relevant)

    new, dupes = store(db, run_id, relevant, started)
    stats.update(new_signals=new, duplicates_skipped=dupes)
    stats["dates_estimated"] = sum(1 for s in relevant if s.published_at is None)
    log.info("collect: %d new signals, %d already known, %d off-topic dropped", new, dupes, stats["off_topic_dropped"])

    stats.update(label_signals(db))
    stats["signals_total"] = db.query_one("SELECT COUNT(*) AS n FROM signals")["n"]
    return stats
