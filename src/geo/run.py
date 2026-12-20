"""Pipeline entry point.

    python -m geo.run --all            # migrate, collect, cluster, sov, content, export
    python -m geo.run --migrate        # just apply DB migrations
    python -m geo.run --collect --cluster
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback

from geo.db import DB

log = logging.getLogger("geo")

STEPS = ["collect", "cluster", "sov", "content", "export"]


def _step_fn(name: str):
    """Import step modules lazily so a missing step (not built yet) doesn't break the others."""
    import importlib

    try:
        module = importlib.import_module(f"geo.{name}")
    except ModuleNotFoundError as exc:
        if exc.name == f"geo.{name}":
            return None
        raise
    return getattr(module, "run")


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="geo.run", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="run every step")
    parser.add_argument("--migrate", action="store_true", help="apply DB migrations only")
    for step in STEPS:
        parser.add_argument(f"--{step}", action="store_true")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    setup_logging(args.verbose)

    selected = STEPS if args.all else [s for s in STEPS if getattr(args, s)]
    if not selected and not args.migrate:
        parser.print_help()
        return 2

    db = DB()
    db.migrate()
    if not selected:
        return 0

    trigger = os.environ.get("GITHUB_EVENT_NAME", "local")
    run_id = db.start_run(kind="all" if args.all else "+".join(selected), trigger=trigger)
    log.info("run %s started (%s, trigger=%s)", run_id, ",".join(selected), trigger)

    stats: dict = {}
    failed: list[str] = []
    for step in selected:
        fn = _step_fn(step)
        if fn is None:
            log.warning("step %s: not implemented yet, skipped", step)
            stats[step] = {"skipped": "not implemented"}
            continue
        log.info("=== step %s ===", step)
        try:
            stats[step] = fn(db, run_id) or {}
            log.info("step %s done: %s", step, stats[step])
        except Exception as exc:  # keep going: later steps may still be useful
            db.conn.rollback()
            failed.append(step)
            stats[step] = {"error": f"{type(exc).__name__}: {exc}"}
            log.error("step %s failed: %s\n%s", step, exc, traceback.format_exc())

    status = "success" if not failed else ("failed" if len(failed) == len(selected) else "partial")
    notes = [f"failed: {', '.join(failed)}"] if failed else []
    notes += [s["notes"] for s in stats.values() if isinstance(s, dict) and s.get("notes")]
    db.finish_run(run_id, status, stats, notes="; ".join(notes) or None)
    log.info("run %s finished: %s", run_id, status)
    db.close()
    return 0 if status == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
