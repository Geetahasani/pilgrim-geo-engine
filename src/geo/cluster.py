"""Step 2: group signals into recurring, specific questions and rank them.

Incremental and stable across runs:
1. Embed signals that have no embedding yet (cached in signals.embedding).
2. Pool = signals never sent to grouping (signals.grouped_run_id IS NULL).
3. If there are no groups yet, or the pool is big enough, the LLM proposes NEW groups from
   micro-clusters of the pool (it sees the existing groups, so it won't duplicate them).
4. The LLM assigns each pool signal to exactly one group (or none). This splits micro-clusters
   that mix unrelated questions.
5. A new group whose member centroid is within `group_match_threshold` of an existing group is
   merged into it, so group_ids stay stable and near-duplicates collapse.
6. Every run: recompute centroids, mentions, recency-weighted score and rank -> group_run_stats.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import numpy as np
from sklearn.cluster import AgglomerativeClustering

from geo import config
from geo.db import DB, from_json, to_json
from geo.embed import embed_texts, normalise
from geo.llm import LLMError, generate_json

log = logging.getLogger(__name__)


def pipeline_cfg() -> dict:
    return config.load("pipeline")


def signal_text(row: dict, limit: int = 500) -> str:
    title = (row.get("title") or "").strip()
    text = (row.get("text") or "").strip()
    if text.startswith(title[:50]):  # YouTube comments: title is the start of the text
        return text[:limit]
    return f"{title}\n{text}"[:limit]


# ---- 1. embeddings ------------------------------------------------------------
def embed_missing(db: DB, types: list[str]) -> int:
    marks = ",".join("?" * len(types))
    rows = db.query(f"SELECT id, title, text FROM signals WHERE embedding IS NULL AND signal_type IN ({marks})", types)
    if not rows:
        return 0
    vecs, model = embed_texts([signal_text(r) for r in rows])
    for r, v in zip(rows, vecs):
        db.execute("UPDATE signals SET embedding = ? WHERE id = ?", (to_json([round(x, 5) for x in v]), r["id"]))
    db.commit()
    log.info("embedded %d signals with %s", len(rows), model)
    return len(rows)


# ---- 3. propose groups ---------------------------------------------------------
_PROPOSE_PROMPT = """You organise real shopper posts about hair fall and hair growth in India for a beauty brand's content team.
Below are clusters of similar posts (YouTube comments, Quora and forum threads; some are in Hinglish or Hindi).
Each line: [cluster id] (number of posts) example posts separated by " || ".

EXISTING GROUPS (already tracked: do NOT propose these again or reword them):
{existing}

CLUSTERS:
{clusters}

Propose NEW question groups for recurring questions in the clusters that the existing groups do not cover.
Rules:
- Each group is ONE specific, recurring question that a brand could answer with one FAQ or article.
  Good: "Does rosemary oil really help hair grow back?", "Which shampoo helps with hair fall caused by dandruff?",
  "Does hair fall come back after stopping minoxidil?". Too vague (never do this): "Hair problems", "Hair care tips", "Hair fall".
- Include the broad buyer questions many posts ask (e.g. "Which hair growth serum works best?", "Which hair oil is best for
  hair fall?", "How can I make my hair grow faster and thicker?") as well as specific ones. A question about one brand's
  product is its own group only when several posts ask about that brand.
- Never put unrelated questions in one group: split them. Merge clusters that ask the same thing in different words or languages.
- Write the label and question in clear, natural English, even when the posts are Hinglish or Hindi.
- Ignore spam, jokes, thanks or praise for the creator, and anything not about hair fall, hair growth, scalp or hair-care products.
- medical = true when a responsible answer needs a doctor: pregnancy or breastfeeding safety, prescription drugs or
  their dose/strength (minoxidil %, finasteride, dutasteride), side effects of medicines, diagnosing or treating a
  condition (thyroid, PCOS, alopecia areata, anaemia), supplement dosing. Give a short medical_reason. Otherwise false.
- Only propose groups supported by at least 2 posts. Aim for {target} new groups.
Return JSON only: {{"groups": [{{"label": "short topic, max 6 words", "question": "canonical question", "medical": false, "medical_reason": ""}}]}}"""


def micro_clusters(vecs: np.ndarray, posts_per_cluster: int, max_clusters: int) -> list[list[int]]:
    """Fixed-size target (~posts_per_cluster each). A distance threshold doesn't work here:
    posts on one topic are all close together, so a threshold lumps them into a handful of clusters."""
    if len(vecs) < 3:
        return [list(range(len(vecs)))]
    k = max(2, min(max_clusters, len(vecs) // posts_per_cluster))
    labels = AgglomerativeClustering(n_clusters=k, metric="cosine", linkage="average").fit_predict(vecs)
    clusters: dict[int, list[int]] = {}
    for i, lab in enumerate(labels):
        clusters.setdefault(int(lab), []).append(i)
    return sorted(clusters.values(), key=len, reverse=True)


def propose_groups(pool: list[dict], vecs: np.ndarray, existing: list[dict], cfg: dict) -> list[dict]:
    clusters = micro_clusters(vecs, cfg["posts_per_micro_cluster"], cfg["max_clusters_in_prompt"])
    shown = clusters[: cfg["max_clusters_in_prompt"]]
    lines = []
    for ci, members in enumerate(shown):
        examples = " || ".join(signal_text(pool[i], 160).replace("\n", " ") for i in members[: cfg["examples_per_cluster"]])
        lines.append(f"[{ci}] ({len(members)}) {examples}")
    existing_txt = "\n".join(f"- {g['canonical_question']}" for g in existing) or "(none yet)"
    target = "25-50" if not existing else "0-20 (0 is fine if nothing new recurs)"
    prompt = _PROPOSE_PROMPT.format(existing=existing_txt, clusters="\n".join(lines), target=target)
    log.info("proposing groups from %d micro-clusters (%d shown)", len(clusters), len(shown))
    data = generate_json(prompt, max_tokens=16000, key="groups", strong=True)
    groups = []
    for g in data.get("groups", []):
        q = (g.get("question") or "").strip()
        if q:
            groups.append({
                "label": (g.get("label") or q)[:80].strip(),
                "question": q,
                "medical": bool(g.get("medical")),
                "medical_reason": (g.get("medical_reason") or "").strip() or None,
            })
    return groups


# ---- 4. assign signals ------------------------------------------------------------
_ASSIGN_PROMPT = """Assign each shopper post about hair fall / hair growth to the ONE group whose question the post is mainly asking or talking about.
Use null when the post fits no group (spam, off-topic, praise for the video, too vague).
Posts may be Hinglish or Hindi.

GROUPS:
{groups}

POSTS:
{posts}

Return JSON only: {{"assign": [{{"i": 0, "g": "G3"}}, {{"i": 1, "g": null}}]}} with one entry per post."""


def assign(pool: list[dict], groups: list[dict], batch_size: int) -> dict[int, str]:
    """Returns {signal_id: group_key}. groups: [{key, question}]."""
    alias = {f"G{i + 1}": g["key"] for i, g in enumerate(groups)}
    group_lines = "\n".join(f"G{i + 1}: {g['question']}" for i, g in enumerate(groups))
    result: dict[int, str] = {}
    for b in range(0, len(pool), batch_size):
        batch = pool[b : b + batch_size]
        posts = "\n".join(f"[{i}] {signal_text(r, 300).replace(chr(10), ' ')}" for i, r in enumerate(batch))
        try:
            data = generate_json(_ASSIGN_PROMPT.format(groups=group_lines, posts=posts), temperature=0, max_tokens=4000, key="assign")
        except LLMError as exc:
            log.error("assign batch %d failed: %s (posts stay ungrouped, retried next run)", b // batch_size, exc)
            for r in batch:
                r["_failed"] = True
            continue
        for item in data.get("assign", []):
            try:
                i, g = int(item.get("i")), item.get("g")
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(batch) and g in alias:
                result[batch[i]["id"]] = alias[g]
        log.info("assigned batch %d/%d", b // batch_size + 1, (len(pool) + batch_size - 1) // batch_size)
    return result


# ---- 6. ranking ---------------------------------------------------------------------
def recency_weights(rows: list[dict], now: datetime, half_life: float) -> dict[int, float]:
    """0.5 ** (age/half_life) for dated signals; undated ones get the median dated weight."""
    weights, undated = {}, []
    for r in rows:
        if r["date_estimated"]:
            undated.append(r["id"])
            continue
        published = datetime.fromisoformat(str(r["published_at"]).replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        age = max((now - published).total_seconds() / 86400, 0)
        weights[r["id"]] = 0.5 ** (age / half_life)
    neutral = float(np.median(list(weights.values()))) if weights else 0.5
    for sid in undated:
        weights[sid] = neutral
    return weights


def compute_stats(db: DB, run_id: int, now: datetime, rank_cfg: dict) -> list[dict]:
    rows = db.query(
        """SELECT sg.group_id, s.id, s.published_at, s.date_estimated, s.embedding
           FROM signal_groups sg JOIN signals s ON s.id = sg.signal_id
           JOIN question_groups g ON g.group_id = sg.group_id WHERE g.active"""
    )
    weights = recency_weights(rows, now, rank_cfg["half_life_days"])
    by_group: dict[str, list[dict]] = {}
    for r in rows:
        by_group.setdefault(r["group_id"], []).append(r)

    stats = []
    for gid, members in by_group.items():
        dated = [str(m["published_at"])[:10] for m in members if not m["date_estimated"]]
        latest = max(dated) if dated else max(str(m["published_at"])[:10] for m in members)
        centroid = normalise([from_json(m["embedding"]) for m in members]).mean(axis=0)
        centroid = centroid / (np.linalg.norm(centroid) or 1)
        db.execute(
            "UPDATE question_groups SET centroid = ?, updated_run_id = ? WHERE group_id = ?",
            (to_json([round(float(x), 5) for x in centroid]), run_id, gid),
        )
        stats.append({
            "group_id": gid,
            "mentions": len(members),
            "score": round(sum(weights[m["id"]] for m in members), 4),
            "latest_date": latest,
        })
    stats.sort(key=lambda s: (s["score"], s["mentions"]), reverse=True)
    for rank, s in enumerate(stats, 1):
        s["rank"] = rank
        db.execute(
            """INSERT INTO group_run_stats (run_id, group_id, mentions, score, rank, latest_date)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (run_id, group_id) DO UPDATE SET mentions = excluded.mentions,
                 score = excluded.score, rank = excluded.rank, latest_date = excluded.latest_date""",
            (run_id, s["group_id"], s["mentions"], s["score"], rank, s["latest_date"]),
        )
    db.commit()
    return stats


# ---- helpers -------------------------------------------------------------------------
def next_group_ids(db: DB, n: int) -> list[str]:
    rows = db.query("SELECT group_id FROM question_groups")
    top = max((int(r["group_id"].split("-")[1]) for r in rows), default=0)
    return [f"qg-{top + i:04d}" for i in range(1, n + 1)]


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    return float(a @ b / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1))


# ---- 5b. refine: split groups that mix different questions ---------------------------------
_REFINE_PROMPT = """A group of shopper posts about hair fall / hair growth (India; some Hinglish or Hindi) is meant to ask ONE question:
"{question}"

POSTS:
{posts}

Check whether these posts really share ONE specific question a brand could answer with one FAQ or article.
- If they do: return "split": false and a "question" that matches what the posts actually ask (clear, natural English,
  specific, not vague; keep the original wording if it already fits).
- If they mix different questions (e.g. side-effect complaints mixed with hair fall after illness), return "split": true
  and 2-4 specific groups, each covering at least 3 posts, and assign every post to one group index or null
  (null = vague, off-topic or a lone question).
- medical = true when a responsible answer needs a doctor (pregnancy/breastfeeding, prescription drugs or doses,
  medicine side effects, diagnosing/treating a condition, supplement dosing); give a short medical_reason.
Return JSON only:
{{"split": false, "question": "...", "label": "max 6 words", "medical": false, "medical_reason": ""}}
or
{{"split": true, "groups": [{{"label": "...", "question": "...", "medical": false, "medical_reason": ""}}],
  "assign": [{{"i": 0, "g": 0}}, {{"i": 1, "g": null}}]}}"""


def refine_group(db: DB, run_id: int, gid: str, counters: dict) -> None:
    g = db.query_one("SELECT canonical_question FROM question_groups WHERE group_id = ?", (gid,))
    members = db.query(
        """SELECT s.id, s.title, s.text, s.embedding FROM signal_groups sg JOIN signals s ON s.id = sg.signal_id
           WHERE sg.group_id = ? ORDER BY s.id""",
        (gid,),
    )
    posts = "\n".join(f"[{i}] {signal_text(m, 200).replace(chr(10), ' ')}" for i, m in enumerate(members))
    try:
        data = generate_json(_REFINE_PROMPT.format(question=g["canonical_question"], posts=posts), max_tokens=6000)
    except LLMError as exc:
        log.warning("refine %s failed: %s (kept as is)", gid, exc)
        return
    if not data.get("split"):
        q = (data.get("question") or "").strip()
        if q and q != g["canonical_question"]:
            # Rewording keeps the medical flag set when the group was proposed (a reword once wrongly
            # flipped a shampoo-choice question to medical).
            db.execute(
                "UPDATE question_groups SET canonical_question = ?, label = COALESCE(?, label) WHERE group_id = ?",
                (q, (data.get("label") or None), gid),
            )
            counters["groups_reworded"] += 1
            log.info("refine %s: reworded -> %r", gid, q)
        return

    subgroups = [x for x in data.get("groups", []) if (x.get("question") or "").strip()]
    by_sub: dict[int, list[dict]] = {}
    for item in data.get("assign", []):
        try:
            i, k = int(item.get("i")), item.get("g")
        except (TypeError, ValueError):
            continue
        if isinstance(k, int) and 0 <= i < len(members) and 0 <= k < len(subgroups):
            by_sub.setdefault(k, []).append(members[i])
    kept = sorted((k for k in by_sub if len(by_sub[k]) >= 3), key=lambda k: len(by_sub[k]), reverse=True)
    if len(kept) < 2:
        log.info("refine %s: split proposed but < 2 usable parts, kept as is", gid)
        return
    db.execute("DELETE FROM signal_groups WHERE group_id = ?", (gid,))
    for n, k in enumerate(kept):
        sub = subgroups[k]
        rows = by_sub[k]
        centroid = normalise([from_json(r["embedding"]) for r in rows]).mean(axis=0)
        cjson = to_json([round(float(x), 5) for x in centroid])
        if n == 0:  # largest part keeps the original id (stability)
            target = gid
            db.execute(
                """UPDATE question_groups SET canonical_question = ?, label = ?, centroid = ?, is_medical = ?,
                       medical_reason = ? WHERE group_id = ?""",
                (sub["question"], sub.get("label") or sub["question"][:80], cjson, bool(sub.get("medical")),
                 sub.get("medical_reason") or None, gid),
            )
        else:
            target = next_group_ids(db, 1)[0]
            db.execute(
                """INSERT INTO question_groups (group_id, canonical_question, label, centroid, created_run_id,
                       updated_run_id, is_medical, medical_reason, active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE)""",
                (target, sub["question"], sub.get("label") or sub["question"][:80], cjson, run_id, run_id,
                 bool(sub.get("medical")), sub.get("medical_reason") or None),
            )
            counters["groups_created"] += 1
        for r in rows:
            db.execute("INSERT INTO signal_groups (signal_id, group_id) VALUES (?, ?) ON CONFLICT DO NOTHING", (r["id"], target))
    counters["groups_split"] += 1
    log.info("refine %s: split into %s", gid, [subgroups[k]["question"] for k in kept])
    db.commit()


def refine_new_groups(db: DB, run_id: int, min_mentions: int, counters: dict) -> None:
    rows = db.query(
        """SELECT g.group_id, COUNT(*) AS n FROM question_groups g JOIN signal_groups sg ON sg.group_id = g.group_id
           WHERE g.created_run_id = ? GROUP BY g.group_id HAVING COUNT(*) >= ? ORDER BY g.group_id""",
        (run_id, min_mentions),
    )
    for r in rows:
        refine_group(db, run_id, r["group_id"], counters)
    db.commit()


# ---- grouping rounds -------------------------------------------------------------------
def create_or_merge(db: DB, run_id: int, proposed: list[dict], assignment: dict[int, str],
                    vec_by_id: dict, prior_centroids: dict, threshold: float, counters: dict) -> dict[str, str]:
    """Map each proposed group key to a group_id: an existing group from an EARLIER run whose centroid
    is within `threshold`, else a new group. Same-run proposals are never merged with each other."""
    key_to_gid: dict[str, str] = {}
    for g in proposed:
        members = [sid for sid, k in assignment.items() if k == g["key"]]
        if not members:
            counters["proposals_without_members"] += 1
            continue
        centroid = normalise([vec_by_id[s] for s in members]).mean(axis=0)
        best_gid, best_sim = None, 0.0
        for gid, c in prior_centroids.items():
            sim = cosine(centroid, c)
            if sim > best_sim:
                best_gid, best_sim = gid, sim
        if best_gid and best_sim >= threshold:
            key_to_gid[g["key"]] = best_gid
            counters["groups_merged"] += 1
            log.info("merged %r into %s (cos %.3f)", g["question"], best_gid, best_sim)
            continue
        gid = next_group_ids(db, 1)[0]
        db.execute(
            """INSERT INTO question_groups (group_id, canonical_question, label, centroid, created_run_id,
                   updated_run_id, is_medical, medical_reason, active)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE)""",
            (gid, g["question"], g["label"], to_json([round(float(x), 5) for x in centroid]), run_id, run_id,
             g["medical"], g["medical_reason"]),
        )
        key_to_gid[g["key"]] = gid
        counters["groups_created"] += 1
    return key_to_gid


def group_pool(db: DB, run_id: int, pool: list[dict], existing: list[dict], ccfg: dict) -> dict:
    """Round 1: assign the pool to existing + newly proposed groups. Round 2+: posts that fit nothing get
    another proposal pass (gap filling), assigned only to the groups proposed in that round."""
    vec_by_id = {r["id"]: v for r, v in zip(pool, normalise([from_json(r["embedding"]) for r in pool]))}
    prior_centroids = {g["group_id"]: from_json(g["centroid"]) for g in existing}  # groups from earlier runs
    counters = {"proposed_groups": 0, "assigned": 0, "groups_created": 0, "groups_merged": 0,
                "proposals_without_members": 0, "rounds": 0, "groups_split": 0, "groups_reworded": 0}
    remaining = pool
    for round_no in range(ccfg.get("max_rounds", 2)):
        known = db.query("SELECT group_id, canonical_question FROM question_groups WHERE active")
        candidates = [{"key": g["group_id"], "question": g["canonical_question"]} for g in known] if round_no == 0 else []
        proposed: list[dict] = []
        if not known or len(remaining) >= ccfg["min_pool_for_new_groups"]:
            vecs = np.array([vec_by_id[r["id"]] for r in remaining])
            proposed = propose_groups(remaining, vecs, known, ccfg)
            for i, g in enumerate(proposed):
                g["key"] = f"r{round_no}-{i}"
            candidates += [{"key": g["key"], "question": g["question"]} for g in proposed]
        if not candidates:
            break
        counters["rounds"] += 1
        counters["proposed_groups"] += len(proposed)
        assignment = assign(remaining, candidates, ccfg["assign_batch_size"])
        key_to_gid = {g["group_id"]: g["group_id"] for g in known}
        key_to_gid.update(create_or_merge(db, run_id, proposed, assignment, vec_by_id, prior_centroids,
                                          ccfg["group_match_threshold"], counters))
        leftover = []
        for r in remaining:
            gid = key_to_gid.get(assignment.get(r["id"], ""))
            if gid:
                db.execute("INSERT INTO signal_groups (signal_id, group_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                           (r["id"], gid))
                counters["assigned"] += 1
            elif not r.get("_failed"):
                leftover.append(r)
        db.commit()
        log.info("round %d: %d proposed, %d assigned, %d left", round_no + 1, len(proposed),
                 len(remaining) - len(leftover), len(leftover))
        remaining = leftover
        if len(remaining) < ccfg["min_pool_for_new_groups"]:
            break

    refine_new_groups(db, run_id, ccfg.get("refine_min_mentions", 15), counters)

    for r in pool:  # failed LLM batches stay NULL so the next run retries them
        if not r.get("_failed"):
            db.execute("UPDATE signals SET grouped_run_id = ? WHERE id = ?", (run_id, r["id"]))
    db.commit()
    ids = [r["id"] for r in pool]
    grouped = db.query_one(
        f"SELECT COUNT(DISTINCT signal_id) AS n FROM signal_groups WHERE signal_id IN ({','.join('?' * len(ids))})", ids
    )["n"]
    counters["unassigned"] = sum(1 for r in pool if not r.get("_failed")) - grouped
    return counters


# ---- step entry point -----------------------------------------------------------------
def run(db: DB, run_id: int) -> dict:
    cfg = pipeline_cfg()
    ccfg, rcfg = cfg["cluster"], cfg["ranking"]
    types = ccfg["signal_types"]
    stats: dict = {"embedded": embed_missing(db, types)}

    marks = ",".join("?" * len(types))
    pool = db.query(
        f"""SELECT id, title, text, embedding FROM signals
            WHERE grouped_run_id IS NULL AND embedding IS NOT NULL AND signal_type IN ({marks}) ORDER BY id""",
        types,
    )
    existing = db.query("SELECT group_id, canonical_question, centroid FROM question_groups WHERE active")
    stats.update(pool=len(pool), existing_groups=len(existing))

    if pool:
        stats.update(group_pool(db, run_id, pool, existing, ccfg))

    ranked = compute_stats(db, run_id, datetime.now(timezone.utc), rcfg)
    stats.update(
        active_groups=len(ranked),
        groups_with_min_mentions=sum(1 for s in ranked if s["mentions"] >= ccfg["min_mentions"]),
        grouped_signals=sum(s["mentions"] for s in ranked),
    )
    return stats
