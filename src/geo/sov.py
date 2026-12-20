"""Step 3: share of voice. Ask each measured model each buyer question N times, detect brands, aggregate.

- Every raw answer is stored (sov_answers, UNIQUE(run_id, model, question_id, repeat_idx)). Re-running the
  step for the same run only asks what is missing or failed, so nothing is re-requested unnecessarily.
- Stability: a brand counts as mentioned for a question when it appears in >= 2 of 3 repeats (majority).
  A question is included only if it has >= 2 successful repeats. Per-repeat SoV and the spread
  ((max - min) / 2) are stored so the dashboard can show "± x pts".
- Sources: models with a search tool give the pages they opened (kind "opened"); others give URLs/domains
  written in the answer text (kind "named_in_answer").
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime

from geo import config
from geo.brand_detect import detect, llm_verifier, urls_named_in_text
from geo.db import DB, from_json, run_date_stamp, to_json
from geo.llm import LLMError, measured_models

log = logging.getLogger(__name__)


def run_date_for(db: DB, run_id: int) -> str:
    row = db.query_one("SELECT started_at FROM runs WHERE id = ?", (run_id,))
    return run_date_stamp(datetime.fromisoformat(str(row["started_at"]).replace("Z", "+00:00")))


def selected_questions() -> list[dict]:
    qs = config.buyer_questions()
    only = os.environ.get("GEO_SOV_QUESTIONS")  # e.g. "q01,q11" for a quick local test
    if only:
        wanted = {q.strip() for q in only.split(",")}
        qs = [q for q in qs if q["id"] in wanted]
    return qs


def existing_ok(db: DB, run_id: int, model: str) -> set[tuple[str, int]]:
    rows = db.query(
        "SELECT question_id, repeat_idx FROM sov_answers WHERE run_id = ? AND model = ? AND answer_text IS NOT NULL",
        (run_id, model),
    )
    return {(r["question_id"], r["repeat_idx"]) for r in rows}


def save_answer(db: DB, run_id: int, run_date: str, model: str, q: dict, k: int, resp=None, error: str | None = None) -> None:
    citations = []
    if resp is not None:
        citations = [{**c, "kind": "opened"} for c in resp.citations]
        if not citations:
            citations = [{**c, "kind": "named_in_answer"} for c in urls_named_in_text(resp.text)]
    params = (
        resp.text if resp else None,
        bool(resp.grounded) if resp else False,
        to_json(citations),
        error,
        to_json(resp.raw) if resp else None,
    )
    db.execute(
        """INSERT INTO sov_answers (run_id, run_date, model, question_id, question_text, repeat_idx,
               answer_text, grounded, cited_urls, error, raw_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (run_id, model, question_id, repeat_idx) DO UPDATE SET
               answer_text = excluded.answer_text, grounded = excluded.grounded, cited_urls = excluded.cited_urls,
               error = excluded.error, raw_json = excluded.raw_json""",
        (run_id, run_date, model, q["id"], q["text"], k, *params),
    )
    db.commit()


def ask_all(db: DB, run_id: int, run_date: str, stats: dict) -> None:
    template = config.prompt_template()
    repeats = config.models().get("defaults", {}).get("repeats", 3)
    questions = selected_questions()
    clients = measured_models()
    only_models = os.environ.get("GEO_SOV_MODELS")  # e.g. "gemini-3.5-flash-lite" to run one model
    if only_models:
        clients = [c for c in clients if c.id in {m.strip() for m in only_models.split(",")}]
    stats["models"] = [c.id for c in clients]
    defaults = config.models().get("defaults", {})
    max_in_a_row = defaults.get("max_failures_in_a_row", 3)
    budget_s = defaults.get("max_minutes_per_model", 40) * 60
    for client in clients:
        done = existing_ok(db, run_id, client.id)
        asked = cached = failed = in_a_row = 0
        skipped = None
        started = time.monotonic()
        grounding = bool(client.spec.get("grounding"))
        for q in questions:
            for k in range(repeats):
                if (q["id"], k) in done:
                    cached += 1
                    continue
                if time.monotonic() - started > budget_s:
                    # e.g. Groq answering one call every few minutes near its daily limit
                    skipped = f"time budget of {budget_s // 60} min used up"
                    log.error("%s: %s, skipping its remaining questions this run", client.id, skipped)
                    break
                try:
                    resp = client.generate(template.format(question=q["text"]), grounding=grounding)
                    save_answer(db, run_id, run_date, client.id, q, k, resp)
                    asked += 1
                    in_a_row = 0
                except LLMError as exc:
                    failed += 1
                    in_a_row += 1
                    save_answer(db, run_id, run_date, client.id, q, k, error=str(exc)[:500])
                    log.error("%s %s#%d failed: %s", client.id, q["id"], k, str(exc)[:200])
                    if "quota exhausted" in str(exc) or in_a_row >= max_in_a_row:
                        # Usually a daily limit (e.g. Groq's 100 requests/day): waiting won't help in this run,
                        # so skip the model instead of failing the run or spending an hour on retries.
                        skipped = "daily limit" if "quota exhausted" in str(exc) else f"{in_a_row} failures in a row"
                        log.error("%s: %s, skipping its remaining questions this run", client.id, skipped)
                        break
            else:
                log.info("%s: %s done", client.id, q["id"])
                continue
            break  # quota exhausted
        stats[client.id] = {"asked": asked, "cached": cached, "failed": failed, "api_calls": client.stats.calls,
                            "retries": client.stats.retries}
        if skipped:
            stats[client.id]["stopped_early"] = skipped
        log.info("%s: asked %d, cached %d, failed %d", client.id, asked, cached, failed)


def detect_mentions(db: DB, run_id: int) -> int:
    """(Re)compute sov_mentions and sov_citations for this run's answers."""
    brands = config.brands()
    verify = llm_verifier()
    answers = db.query("SELECT id, answer_text, cited_urls FROM sov_answers WHERE run_id = ? AND answer_text IS NOT NULL", (run_id,))
    for a in answers:
        citations = from_json(a["cited_urls"]) or []
        cited_domains = {c["domain"] for c in citations}
        found = detect(a["answer_text"], brands, verify)
        db.execute("DELETE FROM sov_mentions WHERE answer_id = ?", (a["id"],))
        db.execute("DELETE FROM sov_citations WHERE answer_id = ?", (a["id"],))
        for b in brands:
            m = found[b["name"]]
            cited = any(d == bd or d.endswith("." + bd) for d in cited_domains for bd in b.get("domains", []))
            db.execute(
                "INSERT INTO sov_mentions (answer_id, brand, mentioned, position, method, cited) VALUES (?, ?, ?, ?, ?, ?)",
                (a["id"], b["name"], m.mentioned, m.position, m.method, cited),
            )
        for c in citations:
            db.execute(
                """INSERT INTO sov_citations (answer_id, url, domain, title, kind) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (answer_id, url) DO NOTHING""",
                (a["id"], c["url"][:2000], c["domain"], (c.get("title") or "")[:300], c.get("kind", "opened")),
            )
    db.commit()
    return len(answers)


def aggregate(db: DB, run_id: int, run_date: str, skipped_models: dict | None = None) -> list[dict]:
    """One row per (model, brand): majority-vote mentions + per-repeat rates and spread.
    Models that answered too few questions are left out and listed in skipped_models."""
    skipped_models = {} if skipped_models is None else skipped_models
    rows = db.query(
        """SELECT a.model, a.question_id, a.repeat_idx, m.brand, m.mentioned
           FROM sov_answers a JOIN sov_mentions m ON m.answer_id = a.id
           WHERE a.run_id = ? AND a.answer_text IS NOT NULL""",
        (run_id,),
    )
    # data[model][brand][question] = {repeat_idx: mentioned}
    data: dict = {}
    for r in rows:
        data.setdefault(r["model"], {}).setdefault(r["brand"], {}).setdefault(r["question_id"], {})[r["repeat_idx"]] = bool(r["mentioned"])
    n_questions = len(selected_questions())
    min_share = config.models().get("defaults", {}).get("min_answered_share", 0.8)
    results = []
    for model, by_brand in data.items():
        answered = max(sum(1 for reps in by_q.values() if len(reps) >= 2) for by_q in by_brand.values())
        if answered < min_share * n_questions:
            # e.g. Groq hit its daily limit part-way: "3/8" wouldn't be comparable with full 25-question runs
            log.warning("%s: only %d of %d questions answered, not counted this run", model, answered, n_questions)
            skipped_models[model] = f"only {answered}/{n_questions} questions answered"
            continue
        for brand, by_q in by_brand.items():
            included = {q: reps for q, reps in by_q.items() if len(reps) >= 2}
            mentioning = sum(1 for reps in included.values() if sum(reps.values()) >= 2)
            repeat_idxs = sorted({k for reps in included.values() for k in reps})
            rates = []
            for k in repeat_idxs:
                answered = [reps[k] for reps in included.values() if k in reps]
                rates.append(round(sum(answered) / len(answered), 4) if answered else 0.0)
            spread = round((max(rates) - min(rates)) / 2, 4) if rates else 0.0
            res = {"model": model, "brand": brand, "answers_mentioning": mentioning,
                   "total_questions": len(included), "repeat_rates": rates, "spread": spread}
            results.append(res)
            db.execute(
                """INSERT INTO sov_results (run_id, run_date, model, brand, answers_mentioning, total_questions,
                       repeat_rates, spread)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (run_id, model, brand) DO UPDATE SET answers_mentioning = excluded.answers_mentioning,
                       total_questions = excluded.total_questions, repeat_rates = excluded.repeat_rates,
                       spread = excluded.spread""",
                (run_id, run_date, model, brand, mentioning, len(included), to_json(rates), spread),
            )
    db.commit()
    return results


def run(db: DB, run_id: int) -> dict:
    run_date = run_date_for(db, run_id)
    stats: dict = {"run_date": run_date}
    ask_all(db, run_id, run_date, stats)
    stats["answers_scored"] = detect_mentions(db, run_id)
    skipped: dict = {}
    results = aggregate(db, run_id, run_date, skipped)
    for model in stats.get("models", []):
        if model not in skipped and stats.get(model, {}).get("asked", 0) + stats.get(model, {}).get("cached", 0) == 0:
            skipped[model] = "no answers"
    if skipped:
        stats["skipped_models"] = skipped
        stats["notes"] = "; ".join(f"{m} skipped: {why}" for m, why in skipped.items())
    for r in results:
        if r["brand"] == "Pilgrim":
            log.info("Pilgrim SoV on %s: %d/%d questions (±%.0f pts across repeats)", r["model"],
                     r["answers_mentioning"], r["total_questions"], r["spread"] * 100)
    stats["sov_rows"] = len(results)
    return stats
