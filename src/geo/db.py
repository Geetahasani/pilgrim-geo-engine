"""Tiny DB layer: Postgres (Supabase) when DATABASE_URL is set, else local SQLite.

Write SQL with `?` placeholders; they are converted to `%s` for Postgres.
Migrations are written in Postgres dialect and lightly rewritten for SQLite.
Files whose first line is `-- postgres-only` are skipped on SQLite (views, RLS).
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from geo.config import DATA_DIR, ROOT, env

log = logging.getLogger(__name__)
MIGRATIONS_DIR = ROOT / "db" / "migrations"

_SQLITE_REWRITES = [
    (r"\bBIGSERIAL PRIMARY KEY\b", "INTEGER PRIMARY KEY AUTOINCREMENT"),
    (r"\bJSONB\b", "TEXT"),
    (r"\bTIMESTAMPTZ\b", "TEXT"),
    (r"\bDOUBLE PRECISION\b", "REAL"),
]


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_date_stamp(dt: datetime | None = None) -> str:
    """run_date format agreed in Phase 0: 2026-12-19T10:32Z (UTC, minute precision)."""
    dt = dt or datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def to_json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False)


def from_json(value: Any) -> Any:
    """JSONB comes back parsed from Postgres but as text from SQLite."""
    if value is None or not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def clean_pg_url(url: str) -> str:
    """Accept the URL as copied from Supabase: drop Prisma-only options (pgbouncer=true) and
    percent-encode a password that contains raw @ : / ? # characters."""
    from urllib.parse import parse_qsl, quote, unquote, urlencode

    scheme, sep, rest = url.partition("://")
    rest, _, query = rest.partition("?")
    if "@" in rest:
        creds, _, hostpart = rest.rpartition("@")
        user, _, pwd = creds.partition(":")
        rest = f"{user}:{quote(unquote(pwd), safe='')}@{hostpart}" if pwd else f"{user}@{hostpart}"
    params = [(k, v) for k, v in parse_qsl(query) if k not in ("pgbouncer", "connection_limit")]
    return f"{scheme}{sep}{rest}" + (f"?{urlencode(params)}" if params else "")


class DB:
    def __init__(self, url: str | None = None, sqlite_path: Path | None = None):
        self.url = url if url is not None else env("DATABASE_URL")
        if self.url:
            import psycopg
            from psycopg.rows import dict_row

            self.dialect = "postgres"
            # prepare_threshold=None: Supabase's transaction pooler (port 6543) can't keep prepared statements.
            self.conn = psycopg.connect(clean_pg_url(self.url), row_factory=dict_row, autocommit=False,
                                        prepare_threshold=None)
            log.info("DB: Postgres")
        else:
            path = sqlite_path or DATA_DIR / "geo.sqlite"
            path.parent.mkdir(parents=True, exist_ok=True)
            self.dialect = "sqlite"
            self.conn = sqlite3.connect(path)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")
            log.info("DB: SQLite at %s", path)

    # ---- basic helpers -------------------------------------------------
    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Any:
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), tuple(params))
        return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        row = self.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- migrations ----------------------------------------------------
    def migrate(self) -> list[str]:
        """Apply any migration in db/migrations not yet recorded. Returns applied versions."""
        bootstrap = "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT)"
        self.execute(bootstrap)
        self.commit()
        done = {r["version"] for r in self.query("SELECT version FROM schema_migrations")}
        applied = []
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = path.stem
            if version in done:
                continue
            sql = path.read_text(encoding="utf-8")
            if self.dialect == "sqlite":
                if sql.lstrip().startswith("-- postgres-only"):
                    log.info("migrate: skip %s (postgres-only)", version)
                    continue
                for pattern, repl in _SQLITE_REWRITES:
                    sql = re.sub(pattern, repl, sql)
                self.conn.executescript(sql)
            else:
                self.conn.execute(sql)
            self.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, utcnow_iso()),
            )
            self.commit()
            applied.append(version)
            log.info("migrate: applied %s", version)
        if not applied:
            log.info("migrate: up to date")
        return applied

    # ---- runs ----------------------------------------------------------
    def start_run(self, kind: str, trigger: str = "local") -> int:
        row = self.execute(
            "INSERT INTO runs (kind, trigger, status, started_at) VALUES (?, ?, 'running', ?) RETURNING id",
            (kind, trigger, utcnow_iso()),
        ).fetchone()
        self.commit()
        return row["id"] if isinstance(row, dict) else row[0]

    def finish_run(self, run_id: int, status: str, stats: dict, notes: str | None = None) -> None:
        self.execute(
            "UPDATE runs SET status = ?, finished_at = ?, stats = ?, notes = ? WHERE id = ?",
            (status, utcnow_iso(), to_json(stats), notes, run_id),
        )
        self.commit()
