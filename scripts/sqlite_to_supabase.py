"""One-off copy of the local SQLite database (data/geo.sqlite) into Supabase Postgres (DATABASE_URL).

Keeps every id, so group ids, run ids and answer ids match the CSVs and BUILD_LOG. Safe to re-run:
rows that already exist are skipped (ON CONFLICT DO NOTHING). Sequences are moved past the copied ids
so the next pipeline run continues from there.

    .venv/bin/python scripts/sqlite_to_supabase.py            # copy
    .venv/bin/python scripts/sqlite_to_supabase.py --check    # only compare row counts
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

from psycopg.types.json import Jsonb

from geo.config import DATA_DIR, env
from geo.db import DB, from_json

# Parents before children (foreign keys).
TABLES = [
    "runs", "signals", "question_groups", "signal_groups", "group_run_stats",
    "sov_answers", "sov_mentions", "sov_citations", "sov_results", "content_drafts", "insights",
]
SERIAL_TABLES = ["runs", "signals", "sov_answers", "content_drafts"]
BATCH = 200


def pg_columns(pg: DB, table: str) -> dict[str, str]:
    rows = pg.query(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ?", (table,))
    return {r["column_name"]: r["data_type"] for r in rows}


def convert(value, pg_type: str):
    if value is None:
        return None
    if pg_type == "boolean":
        return bool(value)
    if pg_type == "jsonb":
        return Jsonb(from_json(value))
    return value


def counts(src: sqlite3.Connection, pg: DB) -> list[tuple[str, int, int]]:
    out = []
    for t in TABLES:
        n_src = src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        n_pg = pg.query_one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
        out.append((t, n_src, n_pg))
    return out


def copy_table(src: sqlite3.Connection, pg: DB, table: str) -> int:
    types = pg_columns(pg, table)
    src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
    cols = [c for c in src_cols if c in types]
    missing = [c for c in src_cols if c not in types]
    if missing:
        sys.exit(f"{table}: columns missing in Postgres: {missing} (run migrations first)")
    sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           "ON CONFLICT DO NOTHING")
    rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
    with pg.conn.cursor() as cur:
        for i in range(0, len(rows), BATCH):
            batch = [[convert(v, types[c]) for c, v in zip(cols, row)] for row in rows[i:i + BATCH]]
            cur.executemany(sql, batch)
    pg.commit()
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="only compare row counts")
    args = ap.parse_args()

    if not env("DATABASE_URL"):
        sys.exit("DATABASE_URL is not set: put the Supabase connection string in .env")
    src = sqlite3.connect(DATA_DIR / "geo.sqlite")
    pg = DB()
    if pg.dialect != "postgres":
        sys.exit("DATABASE_URL must point to Postgres")

    if not args.check:
        print("migrations applied:", pg.migrate() or "none (up to date)")
        for t in TABLES:
            print(f"copying {t} ...", copy_table(src, pg, t), "rows read")
        for t in SERIAL_TABLES:
            pg.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                       f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {t}), 1))")
        pg.commit()

    ok = True
    print(f"\n{'table':<18}{'sqlite':>8}{'supabase':>10}")
    for t, a, b in counts(src, pg):
        ok &= a == b
        print(f"{t:<18}{a:>8}{b:>10}{'' if a == b else '  <- differs'}")
    print("\nall counts match" if ok else "\nsome counts differ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
