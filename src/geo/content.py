"""Step 4: pick the question groups Pilgrim should answer and draft content for them.

Selection: from the latest ranked groups (non-medical, enough mentions), one LLM call maps each group to the
relevant Pilgrim pages and the related fixed buyer questions. Priority = group score x (1 - Pilgrim's mention
rate on those buyer questions in the latest SoV runs), for groups with a relevant Pilgrim product. Top 3 get a
draft, one each as comparison / FAQ / blog section.

Drafts use real shopper posts (quoted, linked) and only the product facts in config/pilgrim_pages.yaml, then
pass the claims check (config/claims.yaml). A failing draft is regenerated once with the flagged phrases;
if it still fails it is stored with passed_claims_check = false and not exported.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from geo import config
from geo.db import DB, to_json
from geo.llm import LLMError, generate_json, utility_llms

log = logging.getLogger(__name__)
FORMATS = ["comparison", "faq", "blog_section"]


# ---- claims check -------------------------------------------------------------------
@dataclass
class ClaimsResult:
    passed: bool
    flagged: list[dict]  # [{phrase, why, line}]


def check_claims(markdown: str, rules: dict | None = None) -> ClaimsResult:
    rules = rules or config.load("claims")
    flagged = []
    allowed = [re.compile(re.escape(a), re.I) for a in rules.get("allowed_phrases", [])]
    checkable = []
    for ln in markdown.splitlines():
        if ln.lstrip().startswith(">"):  # verbatim shopper quotes are not our claims
            continue
        ln = re.sub(r"\]\([^)]*\)", "]", ln)  # markdown link targets
        ln = re.sub(r"https?://\S+", "", ln)  # bare URLs
        for rx in allowed:
            ln = rx.sub("", ln)
        checkable.append(ln)
    body = "\n".join(checkable)
    for rule in rules.get("forbidden", []):
        rx = re.compile(rule["pattern"], re.I)
        for ln in checkable:
            for m in rx.finditer(ln):
                flagged.append({"phrase": m.group(0), "why": rule["why"], "line": ln.strip()[:160]})
    for rule in rules.get("required", []):
        if not re.search(rule["pattern"], body, re.I):
            flagged.append({"phrase": None, "why": rule["why"], "line": ""})
    return ClaimsResult(passed=not flagged, flagged=flagged)


# ---- selection ---------------------------------------------------------------------
_MAP_PROMPT = """You help Pilgrim, an Indian hair-care brand, decide which shopper questions to answer with content.

PILGRIM PAGES (id: title | topics):
{pages}

FIXED BUYER QUESTIONS (id: text):
{buyer}

QUESTION GROUPS (id: question):
{groups}

For each question group, list:
- "pages": ids of Pilgrim PRODUCT or COLLECTION pages that are genuinely relevant to answering it (empty if none;
  e.g. a Mamaearth-only product question or a question about stress has no relevant Pilgrim product),
- "buyer": ids of the fixed buyer questions that ask about the same thing (may be empty),
- "format": the best format for a helpful answer: "comparison" (X vs Y, which is better), "faq" (a direct
  question with a short answer), or "blog_section" (needs a longer explanation or how-to).
Return JSON only: {{"groups": [{{"id": "qg-0001", "pages": ["redensyl-serum"], "buyer": ["q02"], "format": "faq"}}]}}"""


def latest_pilgrim_rates(db: DB) -> dict[str, float]:
    """Per buyer question: share of (model, latest run) where Pilgrim is mentioned in >=2 of 3 repeats."""
    rows = db.query(
        """SELECT a.model, a.question_id, a.run_id, SUM(CASE WHEN m.mentioned THEN 1 ELSE 0 END) AS hits, COUNT(*) AS n
           FROM sov_answers a JOIN sov_mentions m ON m.answer_id = a.id
           WHERE m.brand = 'Pilgrim' AND a.answer_text IS NOT NULL
             AND a.run_id = (SELECT MAX(a2.run_id) FROM sov_answers a2 WHERE a2.model = a.model AND a2.answer_text IS NOT NULL)
           GROUP BY a.model, a.question_id, a.run_id"""
    )
    per_q: dict[str, list[int]] = {}
    for r in rows:
        if r["n"] >= 2:
            per_q.setdefault(r["question_id"], []).append(1 if r["hits"] >= 2 else 0)
    return {q: sum(v) / len(v) for q, v in per_q.items()}


def select_groups(db: DB, n: int = 3, pool_size: int = 20) -> list[dict]:
    cfg = config.load("pipeline")
    row = db.query_one("SELECT MAX(run_id) AS r FROM group_run_stats")
    if not row or row["r"] is None:
        return []
    groups = db.query(
        """SELECT g.group_id, g.canonical_question, s.score, s.mentions, s.rank
           FROM group_run_stats s JOIN question_groups g ON g.group_id = s.group_id
           WHERE s.run_id = ? AND NOT g.is_medical AND s.mentions >= ? ORDER BY s.rank LIMIT ?""",
        (row["r"], max(cfg["cluster"]["min_mentions"], 5), pool_size),
    )
    pages = {p["id"]: p for p in config.pilgrim_pages()}
    buyer = {q["id"]: q["text"] for q in config.buyer_questions()}
    prompt = _MAP_PROMPT.format(
        pages="\n".join(f"{p['id']}: {p['title']} | {', '.join(p.get('topics', []))}" for p in pages.values()),
        buyer="\n".join(f"{k}: {v}" for k, v in buyer.items()),
        groups="\n".join(f"{g['group_id']}: {g['canonical_question']}" for g in groups),
    )
    mapping = {m.get("id"): m for m in generate_json(prompt, key="groups", strong=True, max_tokens=6000).get("groups", [])}
    rates = latest_pilgrim_rates(db)
    overall = sum(rates.values()) / len(rates) if rates else 0.0

    candidates = []
    for g in groups:
        m = mapping.get(g["group_id"]) or {}
        product_pages = [pid for pid in m.get("pages", []) if pid in pages and pages[pid]["type"] in ("product", "collection")]
        if not product_pages:
            continue
        related = [q for q in m.get("buyer", []) if q in rates]
        pilgrim_rate = sum(rates[q] for q in related) / len(related) if related else overall
        candidates.append({
            **g,
            "pages": product_pages,
            "buyer_questions": related,
            "pilgrim_rate": round(pilgrim_rate, 3),
            "format": m.get("format") if m.get("format") in FORMATS else "faq",
            "priority": round(g["score"] * (1 - pilgrim_rate), 3),
        })
    candidates.sort(key=lambda c: c["priority"], reverse=True)

    # Top n by priority get drafts; then give each a distinct format, keeping its preferred one when free.
    # ("Which ... is best?" questions make natural comparisons.)
    chosen = candidates[:n]
    used: set[str] = set()
    for c in chosen:
        if c["format"] in used:
            prefer = ["comparison"] if re.search(r"\b(which|best|better|vs)\b", c["canonical_question"], re.I) else []
            free = [f for f in prefer + FORMATS if f not in used]
            c["format"] = free[0] if free else c["format"]
        used.add(c["format"])
    log.info("content candidates: %s", [(c["group_id"], c["format"], c["priority"]) for c in candidates[:8]])
    return chosen + candidates[n:]  # the rest are backups if a draft fails the claims check


# ---- drafting ----------------------------------------------------------------------
FORMAT_GUIDE = {
    "faq": "An FAQ entry set: the main question as an H2 with a direct 2-3 sentence answer first, then 3-4 related "
           "follow-up questions shoppers ask (H3) with short answers.",
    "blog_section": "A blog section (500-700 words): an H2 title, a short direct answer up top, then 2-4 H3 subsections "
                    "that explain the why and the how, with practical steps.",
    "comparison": "A comparison (450-650 words): an H2 title, a one-paragraph bottom line, a markdown comparison table "
                  "of the options (what it is, how it's used, what the evidence says, who it may suit), then guidance on "
                  "choosing. Compare ingredients or approaches, not competitor brands.",
}

_DRAFT_PROMPT = """Write brand-publishable content for Pilgrim (discoverpilgrim.com), an Indian hair-care brand.
It must directly answer a real question that Indian shoppers keep asking online.

QUESTION: {question}
FORMAT: {format_guide}

WHAT SHOPPERS ACTUALLY WROTE (real posts; some Hinglish):
{posts}

PILGRIM PRODUCTS YOU MAY MENTION (use only these facts; do not invent claims, results, percentages or prices):
{products}

RULES (strict):
- Helpful, factual and non-salesy: answer the question first. Mention Pilgrim products at most twice, naturally,
  as one option among approaches, with a markdown link to the product page given above.
- NO medical claims. Never say a product or ingredient cures, regrows, stops, prevents, treats, reverses or heals hair
  loss, and never use "guaranteed", "100%", "clinically proven", "proven to", "permanent", "miracle", "no side effects".
  Use hedged wording such as "may help reduce hair fall due to breakage", "may support thicker-looking hair",
  "some small studies suggest", "results vary".
- The question is in shoppers' words and may say "regrow", "cure" or "stop hair fall": rephrase it in compliant
  language for the title and every heading (e.g. "Which hair growth serum is best for thinning hair?").
- Do not name medicines (minoxidil, finasteride) or give medical advice outside the quotes; just say a
  dermatologist can advise. No medicine rows or columns in tables.
- Only state causes that are well established: e.g. hard water may cause dryness and breakage; never say it
  clogs follicles or is the root cause of hair loss.
- Include a short line recommending a dermatologist for sudden, patchy or persistent hair fall.
- Write in clear natural English for Indian shoppers. Use ₹ only if a price is given (none are, so avoid prices).
- End with a "## What shoppers are asking" section: 3-4 of the posts above as markdown blockquotes (translate
  Hinglish to English in brackets if needed), each followed by its source link. Pick posts that ask or describe
  the problem; never quote a post that promotes another brand. Quotes must be on this article's topic: skip posts
  about a different concern (e.g. whether a product suits a child) unless the article addresses it.
- Shoppers often ask whether products suit children or teens. Where relevant (e.g. everyday shampoos), you may add
  one short FAQ line: "Check the label for age guidance; for children, ask a paediatrician or dermatologist."
  Never say a product is safe or suitable for children or teens unless the product facts above say so.
- For a comparison of hair growth serums, compare ingredient approaches (e.g. Redensyl, Anagain, peptides,
  rosemary, caffeine) rather than competitor brands.
{feedback}
Return JSON only: {{"title": "...", "markdown": "..."}}"""


def source_posts(db: DB, group_id: str, k: int = 8) -> list[dict]:
    # Quotes come from people asking (questions, pain points), not product endorsements, which are often
    # competitor promotion a brand wouldn't publish. Recommendations are used only if too few others exist.
    rows = db.query(
        """SELECT s.url, s.title, s.text, s.source, s.published_at, s.date_estimated, s.signal_type
           FROM signal_groups sg JOIN signals s ON s.id = sg.signal_id
           WHERE sg.group_id = ? ORDER BY s.date_estimated, s.published_at DESC""",
        (group_id,),
    )
    asking = [r for r in rows if r["signal_type"] in ("question", "pain_point")]
    rows = asking if len(asking) >= 4 else asking + [r for r in rows if r not in asking]
    # mix sources: alternate forum / youtube, prefer longer, more specific posts
    rows.sort(key=lambda r: len(r["text"] or r["title"] or ""), reverse=True)
    by_src: dict[str, list[dict]] = {}
    for r in rows:
        by_src.setdefault(r["source"], []).append(r)
    mixed = []
    while len(mixed) < k and any(by_src.values()):
        for src in list(by_src):
            if by_src[src] and len(mixed) < k:
                mixed.append(by_src[src].pop(0))
    return mixed


def draft(group: dict, posts: list[dict], feedback: str = "") -> dict:
    pages = {p["id"]: p for p in config.pilgrim_pages()}
    products = "\n".join(f"- {pages[pid]['title']} ({pages[pid]['url']}): {pages[pid].get('facts', '')}" for pid in group["pages"])
    post_lines = "\n".join(
        f"- \"{((p['text'] or p['title']) or '').strip().replace(chr(10), ' ')[:300]}\" ({p['url']})" for p in posts
    )
    prompt = _DRAFT_PROMPT.format(
        question=group["canonical_question"],
        format_guide=FORMAT_GUIDE[group["format"]],
        posts=post_lines,
        products=products,
        feedback=feedback,
    )
    data = generate_json(prompt, temperature=0.4, max_tokens=8000, strong=True)
    return {"title": (data.get("title") or group["canonical_question"]).strip(), "markdown": (data.get("markdown") or "").strip()}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def render_file(group: dict, d: dict, result: ClaimsResult, posts: list[dict]) -> str:
    pages = {p["id"]: p for p in config.pilgrim_pages()}
    lines = [
        "---",
        f"title: \"{d['title']}\"",
        f"group_id: {group['group_id']}",
        f"format: {group['format']}",
        f"source_question: \"{group['canonical_question']}\"",
        f"mentions: {group['mentions']}",
        f"pilgrim_mention_rate_on_related_buyer_questions: {group['pilgrim_rate']}",
        f"related_buyer_questions: [{', '.join(group['buyer_questions'])}]",
        f"claims_check: {'passed' if result.passed else 'FAILED'}",
        "pilgrim_pages:",
        *[f"  - {pages[pid]['url']}" for pid in group["pages"]],
        "source_threads:",
        *[f"  - {p['url']}" for p in posts],
        "---",
        "",
        d["markdown"],
        "",
    ]
    return "\n".join(lines)


def make_draft(group: dict, posts: list[dict], stats: dict) -> tuple[dict, ClaimsResult]:
    """Draft, check, and regenerate once with the exact flagged lines if the check fails."""
    d = draft(group, posts)
    result = check_claims(d["markdown"])
    if not result.passed:
        stats["regenerated"] += 1
        issues = "; ".join(
            f"'{f['phrase']}' ({f['why']}) in the line: {f['line']}" if f["phrase"] else f["why"] for f in result.flagged
        )
        log.warning("%s: claims check failed (%s); regenerating", group["group_id"], issues[:300])
        feedback = (f"\nYOUR PREVIOUS DRAFT FAILED THE CLAIMS CHECK: {issues}. "
                    "Rewrite those lines (including headings) without these words.\n")
        d = draft(group, posts, feedback=feedback)
        result = check_claims(d["markdown"])
    return d, result


def file_key(name: str) -> tuple[str, str]:
    """'qg-0007-comparison-which-is-best.md' -> ('qg-0007', 'comparison')."""
    parts = name.split("-", 3)
    return f"{parts[0]}-{parts[1]}", parts[2] if len(parts) > 2 else ""


def mark_published(db: DB, names: list[str]) -> None:
    """Flag the drafts that are live in output/content, so the dashboard shows the same ones."""
    db.execute("UPDATE content_drafts SET published = ? WHERE published = ?", (False, True))
    for name in names:
        group_id, fmt = file_key(name)
        row = db.query_one(
            "SELECT id FROM content_drafts WHERE group_id = ? AND format = ? AND passed_claims_check = ? "
            "ORDER BY run_id DESC LIMIT 1", (group_id, fmt, True))
        if row:
            db.execute("UPDATE content_drafts SET published = ? WHERE id = ?", (True, row["id"]))
    db.commit()


def run(db: DB, run_id: int, wanted: int = 3) -> dict:
    """Draft content for the top groups. A published draft is only replaced by a new one that passes the
    claims check: if a group's new draft fails, its previous draft stays; if fewer than `wanted` new drafts
    pass (e.g. the LLM is down), earlier drafts are kept to fill the gap."""
    if not utility_llms():
        return {"skipped": "no LLM key"}
    try:
        candidates = select_groups(db, n=wanted)
    except LLMError as exc:
        log.error("content selection failed, keeping the current drafts: %s", exc)
        return {"error": str(exc)[:200]}
    out_dir = config.OUTPUT_DIR / "content"
    out_dir.mkdir(parents=True, exist_ok=True)
    old_files = sorted(f.name for f in out_dir.glob("*.md"))
    old_by_group = {file_key(n)[0]: n for n in old_files}
    stats = {"selected": [], "passed": 0, "failed": 0, "regenerated": 0}
    written: list[str] = []  # new drafts that passed
    kept: list[str] = []  # previous drafts kept because the new one failed
    free_formats: list[str] = []  # formats of failed drafts with nothing to keep, for the next backup candidate

    def keep_previous_or_free_slot(group: dict) -> None:
        old = old_by_group.get(group["group_id"])
        if old and old not in kept:
            kept.append(old)
            log.warning("%s: new draft not usable, keeping the previous one (%s)", group["group_id"], old)
        else:
            free_formats.append(group["format"])

    for i, group in enumerate(candidates):
        if len(written) + len(kept) >= wanted:
            break
        if i >= wanted:
            if not free_formats:
                break
            group["format"] = free_formats.pop(0)
        stats["selected"].append(group["group_id"])
        posts = source_posts(db, group["group_id"])
        try:
            d, result = make_draft(group, posts, stats)
        except LLMError as exc:
            log.error("%s: drafting failed: %s", group["group_id"], exc)
            stats["failed"] += 1
            keep_previous_or_free_slot(group)
            continue
        db.execute(
            """INSERT INTO content_drafts (group_id, run_id, format, title, markdown, source_urls, pilgrim_urls,
                   passed_claims_check, flagged_phrases)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (group_id, run_id, format) DO UPDATE SET title = excluded.title, markdown = excluded.markdown,
                   source_urls = excluded.source_urls, pilgrim_urls = excluded.pilgrim_urls,
                   passed_claims_check = excluded.passed_claims_check, flagged_phrases = excluded.flagged_phrases""",
            (group["group_id"], run_id, group["format"], d["title"], d["markdown"], to_json([p["url"] for p in posts]),
             to_json([p["url"] for p in config.pilgrim_pages() if p["id"] in group["pages"]]), result.passed,
             to_json(result.flagged)),
        )
        db.commit()
        if result.passed:
            stats["passed"] += 1
            name = f"{group['group_id']}-{group['format']}-{slugify(d['title'])}.md"
            (out_dir / name).write_text(render_file(group, d, result, posts), encoding="utf-8")
            written.append(name)
        else:
            stats["failed"] += 1
            log.error("%s: still fails claims check, not exported: %s", group["group_id"], result.flagged)
            keep_previous_or_free_slot(group)

    # Still short (e.g. LLM errors): keep other previous drafts rather than publish fewer.
    covered = {file_key(n)[0] for n in written + kept}
    for name in old_files:
        if len(written) + len(kept) >= wanted:
            break
        if name not in kept and name not in written and file_key(name)[0] not in covered:
            kept.append(name)
            covered.add(file_key(name)[0])
    final = written + [n for n in kept if n not in written]
    for f in out_dir.glob("*.md"):
        if f.name not in final:
            f.unlink()
    mark_published(db, final)
    stats["files"] = final
    if kept:
        stats["kept_previous"] = kept
        stats["notes"] = f"kept {len(kept)} previous draft(s) because new ones failed or were missing"
    return stats
