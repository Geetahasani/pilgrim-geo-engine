from datetime import datetime, timezone

from geo.collect import heuristic_type, is_relevant, store
from geo.db import DB
from geo.sources.base import Signal
from geo.sources.reddit import normalize_reddit_url, subreddit_of


def test_reddit_url_normalisation():
    canon = "https://www.reddit.com/r/IndianSkincareAddicts/comments/abc123/best_shampoo/"
    for variant in [
        "https://www.reddit.com/r/IndianSkincareAddicts/comments/abc123/best_shampoo/",
        "https://old.reddit.com/r/IndianSkincareAddicts/comments/ABC123/best_shampoo?utm_source=x",
        "https://reddit.com/r/IndianSkincareAddicts/comments/abc123/best_shampoo/k9xyz12/",
    ]:
        assert normalize_reddit_url(variant) == canon
    assert normalize_reddit_url("https://www.reddit.com/r/IndianSkincareAddicts/") is None  # not a thread
    assert normalize_reddit_url("https://notreddit.com/r/x/comments/abc/") is None
    assert subreddit_of(canon) == "IndianSkincareAddicts"


def test_relevance_filter():
    filt = {"min_chars": 10, "keywords": ["hair fall", "minoxidil"]}
    assert is_relevant(Signal("s", "u", title="Hair fall after delivery, help"), filt)
    assert not is_relevant(Signal("s", "u", title="Best sunscreen for oily skin?"), filt)


def test_heuristic_type():
    assert heuristic_type("Which shampoo for hair fall?", "") == "question"
    assert heuristic_type("How do I stop shedding", "") == "question"
    assert heuristic_type("Rosemary oil 3 months results", "my experience so far") == "recommendation"
    assert heuristic_type("Losing so much hair after covid", "") == "pain_point"


def test_store_is_idempotent_and_fills_estimated_dates(tmp_path):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    r1 = db.start_run("collect")
    sigs = [
        Signal("reddit_search", "https://www.reddit.com/r/a/comments/1/x/", title="q1"),  # no date
        Signal("reddit_search", "https://www.reddit.com/r/a/comments/2/y/", title="q2",
               published_at=datetime(2026, 5, 1, tzinfo=timezone.utc)),
    ]
    assert store(db, r1, sigs, now) == (2, 0)
    row = db.query_one("SELECT date_estimated FROM signals WHERE url LIKE '%/1/x/'")
    assert row["date_estimated"] == 1

    # second run: same two threads (one now with a real date) + one new thread
    r2 = db.start_run("collect")
    sigs[0].published_at = datetime(2026, 6, 1, tzinfo=timezone.utc)
    sigs.append(Signal("reddit_search", "https://www.reddit.com/r/a/comments/3/z/", title="q3"))
    assert store(db, r2, sigs, now) == (1, 2)
    assert db.query_one("SELECT COUNT(*) AS n FROM signals")["n"] == 3
    row = db.query_one("SELECT date_estimated, published_at, first_seen_run_id, last_seen_run_id FROM signals WHERE url LIKE '%/1/x/'")
    assert row["date_estimated"] == 0 and row["published_at"].startswith("2026-06-01")
    assert (row["first_seen_run_id"], row["last_seen_run_id"]) == (r1, r2)


def test_generic_url_normalisation():
    from geo.sources.urls import base_domain, normalize_url

    assert normalize_url("https://m.mouthshut.com/review/x-shampoo-review-abc/?ref=1#top") == "https://mouthshut.com/review/x-shampoo-review-abc"
    assert normalize_url("https://www.mouthshut.com/review/x-shampoo-review-abc") == "https://mouthshut.com/review/x-shampoo-review-abc"
    assert normalize_url("https://www.quora.com/What-is-the-best-shampoo") == "https://quora.com/What-is-the-best-shampoo"
    assert normalize_url("ftp://x") is None
    assert base_domain("https://www.quora.com/a") == "quora.com"
