from geo.db import DB, run_date_stamp
from datetime import datetime, timezone


def make_db(tmp_path):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    return db


def test_migrations_are_idempotent(tmp_path):
    db = make_db(tmp_path)
    assert db.migrate() == []  # second call applies nothing
    tables = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ["runs", "signals", "question_groups", "sov_answers", "sov_results", "content_drafts"]:
        assert t in tables


def test_signal_insert_is_idempotent(tmp_path):
    db = make_db(tmp_path)
    run_id = db.start_run("test")
    sql = "INSERT INTO signals (source, url, title, first_seen_run_id) VALUES (?, ?, ?, ?) ON CONFLICT (url) DO NOTHING"
    for _ in range(2):
        db.execute(sql, ("reddit_search", "https://reddit.com/r/x/1", "t", run_id))
    db.commit()
    assert db.query_one("SELECT COUNT(*) AS n FROM signals")["n"] == 1


def test_run_date_format():
    assert run_date_stamp(datetime(2026, 12, 19, 10, 32, 59, tzinfo=timezone.utc)) == "2026-12-19T10:32Z"


def test_run_lifecycle(tmp_path):
    db = make_db(tmp_path)
    rid = db.start_run("all")
    db.finish_run(rid, "success", {"collect": {"new": 3}})
    row = db.query_one("SELECT status, stats FROM runs WHERE id = ?", (rid,))
    assert row["status"] == "success" and '"new": 3' in row["stats"]


def test_clean_pg_url_encodes_password_and_drops_prisma_option():
    from geo.db import clean_pg_url
    url = "postgresql://postgres.abc:p@ss:w0rd@host.example.com:6543/postgres?pgbouncer=true"
    assert clean_pg_url(url) == "postgresql://postgres.abc:p%40ss%3Aw0rd@host.example.com:6543/postgres"
    already = "postgresql://u:p%40ss@h:5432/db?sslmode=require"
    assert clean_pg_url(already) == already
