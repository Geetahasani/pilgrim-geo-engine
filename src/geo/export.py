"""Step 5: write the required files under output/.

questions.csv:       group_id, question, mentions, latest_date, example_urls  (top N, ' | ' separated URLs)
share_of_voice.csv:  run_date, model, brand, answers_mentioning, total_questions  (appended across runs:
                     existing rows are kept, rows for runs in the DB are added/updated; no duplicates)
(content/ is added in a later phase.)
"""
from __future__ import annotations

import csv
import logging
from datetime import datetime, timezone

from geo import config
from geo.cluster import recency_weights
from geo.db import DB, to_json, utcnow_iso

log = logging.getLogger(__name__)

QUESTIONS_COLUMNS = ["group_id", "question", "mentions", "latest_date", "example_urls"]


def latest_ranked_groups(db: DB, top_n: int, min_mentions: int) -> list[dict]:
    row = db.query_one("SELECT MAX(run_id) AS run_id FROM group_run_stats")
    if not row or row["run_id"] is None:
        return []
    return db.query(
        """SELECT s.group_id, g.canonical_question AS question, g.label, g.is_medical, s.mentions, s.score,
                  s.rank, s.latest_date
           FROM group_run_stats s JOIN question_groups g ON g.group_id = s.group_id
           WHERE s.run_id = ? AND s.mentions >= ?
           ORDER BY s.rank LIMIT ?""",
        (row["run_id"], min_mentions, top_n),
    )


def example_urls(db: DB, group_id: str, n: int, half_life: float) -> list[str]:
    """Up to n URLs, most recent-weighted first, mixing sources (forum + YouTube) when possible."""
    rows = db.query(
        """SELECT s.id, s.url, s.source, s.published_at, s.date_estimated
           FROM signal_groups sg JOIN signals s ON s.id = sg.signal_id WHERE sg.group_id = ?""",
        (group_id,),
    )
    weights = recency_weights(rows, datetime.now(timezone.utc), half_life)
    rows.sort(key=lambda r: weights[r["id"]], reverse=True)
    picked, sources = [], set()
    for r in rows:  # first pass: best signal from each source
        if r["source"] not in sources:
            picked.append(r)
            sources.add(r["source"])
    for r in rows:  # fill remaining slots by weight
        if len(picked) >= n:
            break
        if r not in picked:
            picked.append(r)
    picked = picked[:n]
    picked.sort(key=lambda r: weights[r["id"]], reverse=True)
    return [r["url"] for r in picked]


def write_questions_csv(db: DB) -> int:
    cfg = config.load("pipeline")
    groups = latest_ranked_groups(db, cfg["ranking"]["top_n"], cfg["cluster"]["min_mentions"])
    path = config.OUTPUT_DIR / "questions.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(QUESTIONS_COLUMNS)
        for g in groups:
            urls = example_urls(db, g["group_id"], cfg["export"]["example_urls"], cfg["ranking"]["half_life_days"])
            w.writerow([g["group_id"], g["question"], g["mentions"], g["latest_date"], " | ".join(urls)])
    log.info("wrote %s (%d groups)", path, len(groups))
    return len(groups)


SOV_COLUMNS = ["run_date", "model", "brand", "answers_mentioning", "total_questions"]


def write_sov_csv(db: DB) -> int:
    """Merge DB results into the committed CSV keyed by (run_date, model, brand), so history survives even
    if the DB is rebuilt (e.g. local SQLite vs Supabase) and a re-export never duplicates a row."""
    path = config.OUTPUT_DIR / "share_of_voice.csv"
    rows: dict[tuple, dict] = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows[(r["run_date"], r["model"], r["brand"])] = r
    for r in db.query(f"SELECT {', '.join(SOV_COLUMNS)} FROM sov_results WHERE total_questions > 0"):
        rows[(r["run_date"], r["model"], r["brand"])] = {k: r[k] for k in SOV_COLUMNS}
    brand_order = [b["name"] for b in config.brands()]
    ordered = sorted(rows.values(), key=lambda r: (r["run_date"], r["model"],
                     brand_order.index(r["brand"]) if r["brand"] in brand_order else 99))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SOV_COLUMNS)
        w.writeheader()
        w.writerows(ordered)
    log.info("wrote %s (%d rows)", path, len(ordered))
    return len(ordered)


def sync_insights(db: DB) -> int:
    """Upsert config/insights.yaml into the insights table so the dashboard shows them."""
    items = config.load("insights").get("insights", [])
    for it in items:
        db.execute(
            "INSERT INTO insights (id, title, detail, evidence, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET title = excluded.title, detail = excluded.detail, "
            "evidence = excluded.evidence, updated_at = excluded.updated_at",
            (it["id"], it["title"], it.get("detail"), to_json(it.get("evidence", [])), utcnow_iso()),
        )
    db.commit()
    return len(items)


def run(db: DB, run_id: int) -> dict:
    return {"questions_csv_rows": write_questions_csv(db), "sov_csv_rows": write_sov_csv(db),
            "insights": sync_insights(db)}
