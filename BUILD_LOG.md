# Build log

## What I built

A weekly pipeline that finds what Indian shoppers ask about hair fall and hair growth.
It measures how often AI answers mention Pilgrim versus 5 competitors, and which sources they cite.
It then drafts 3 claims-safe articles for the topics where Pilgrim is least visible.

- Dashboard: https://web-wine-rho-86.vercel.app (no login)
- Repo: https://github.com/Geetahasani/pilgrim-geo-engine

## Q1. What do people ask?

**Sources.** Both use official APIs only.
- Exa search over public forums: Quora, MouthShut, IndusLadies, BabyChakra (15 queries a run).
- YouTube Data API v3: comments on recent Indian hair-fall videos (6 search terms × 5 videos).
- **No Reddit.** Its public JSON returns 403 and new API access is closed. Tavily and Exa both return 0 reddit.com results.
  Scraping or logging in is not allowed, so `sources/reddit.py` is a stub for later.

**Cleaning.** URLs are normalised, so each post is stored once. Off-topic posts are dropped. An LLM labels the rest.

**Grouping.** Done in `geo.cluster`; only new posts are handled each week.
1. Embed posts with `gemini-embedding-001` (768 dims).
2. Pre-cluster them into small micro-clusters.
3. A stronger Gemini model names specific questions and flags medical ones.
4. A light Gemini model puts each post into one group, or none.
5. Big new groups get a check that splits or rewords mixed groups.
6. A new group close to an older group (cosine ≥ 0.88) is merged into it, so IDs stay stable.

**Ranking.** Score = sum of 0.5^(age / 90 days). Undated posts get the median weight.
The top 30 groups with 2+ mentions go to `output/questions.csv`, with up to 3 example URLs (forum and YouTube mixed).

## Q2. What content should we create?

**Picking topics** (`geo.content`):
- Candidates are top-ranked groups that are not medical and have 5+ mentions.
- An LLM links each group to relevant Pilgrim pages from `config/pilgrim_pages.yaml`.
- Priority = group score × (1 − Pilgrim's share of voice on related buyer questions).
- The top 3 get drafts in 3 formats: comparison, FAQ and blog section.

**Writing.** Drafts answer first, use hedged words, and state only product facts from the YAML.
They end with real shopper quotes and links. Drafts are in `output/content/`.

**Claims check** (`config/claims.yaml`):
- Blocks cure, regrow, stop/prevent/treat hair fall, guaranteed, clinically proven, and similar phrases.
- Blocks medicine names outside quotes, "clogs follicles", and child-safety claims.
- Requires a dermatologist line.
- A failing draft is regenerated once. If it still fails, the previous draft stays.

## Q3. Is it working?

**Models** (all free): `gemini-3.5-flash-lite`, Groq `gpt-oss-120b` and `exa-answer`.
Exa returns the pages it used; these are the "opened" cited sources.

**Why not ChatGPT or Perplexity:** their APIs are paid and browser automation is not allowed.
Both are in `config/models.yaml`, disabled. Adding a key and setting `enabled: true` turns one on.

**Method:**
- 25 fixed buyer questions (q01–q25), asked 3 times each per model.
- The prompt is only `I'm a shopper in India. {question}`. A brand counts for a question if it appears in 2 of 3 answers.
- Spread = (max − min) / 2 of the 3 per-repeat rates.
- A model with less than 80% of questions answered is skipped, not half-counted.

Results are in `output/share_of_voice.csv`, one row per run, model and brand.

**Latest run (2026-12-20, 25 questions):**

| Brand | Gemini | Groq | Exa |
|---|---|---|---|
| Pilgrim | 10 | 0 | 1 |
| Minimalist | 15 | 0 | 1 |
| Mamaearth | 12 | 16 | 3 |
| Plum | 4 | 0 | 0 |
| WOW Skin Science | 2 | 13 | 1 |
| The Derma Co | 1 | 1 | 0 |

## What I tested

- **Weekly GitHub run:** a manual run on 2026-12-20 succeeded: 225 of 225 answers, 0 failures.
  The pipeline took 71 minutes (the whole job 1h40m) and committed `output/` back.
- **Second run adds no duplicates:**
  - The first local runs found 807 new posts, then 18 new and 790 already known.
  - The CI run found 177 new and 629 already known.
  - Supabase now has 1,002 posts with 1,002 distinct URLs.
  - The CSV has no repeated (run_date, model, brand) rows.
- **Groups stay stable:** the CI run proposed 6 groups. All 6 merged into existing ones; still 44 groups.
- **Share of voice is stable:** Gemini moved by at most 2 questions per brand from Dec 19 to Dec 20
  (Pilgrim 11 → 10). Spreads are ±0–10 pts.
- **Claims check:** it caught "cure", "regrow", "permanently" and a heading that repeated "regrowing".
  In the CI run, 1 draft failed once, was regenerated, then passed. All 3 published drafts pass.
- **37 tests pass** (`pytest`): URL dedup, brand detection ("a plum every day" is not Plum), JSON parsing,
  claims patterns, keeping old drafts, and skipping models that hit limits.

## What I tried and dropped

| Tried | Why dropped | Used instead |
|---|---|---|
| Reddit API / `.json` | 403; new API access closed | Exa forums + YouTube |
| Tavily search | 0 reddit.com results | Exa |
| Brave Search API | needs a credit card | Exa |
| Gemini Search grounding | free tier has 0 quota (429) | ungrounded Gemini + Exa /answer for sources |
| Groq `browser_search` | ~50k tokens per answer; daily cap is 200k | Groq without tools |
| Groq Compound | decommissioned | Groq `gpt-oss-120b` |
| Prompt asking for brands | inflates every brand's mentions | plain shopper prompt |
| Distance-threshold clustering | made only 2 clusters | fixed micro-cluster count + LLM groups |
| Merging similar groups within a run | swallowed distinct topics | merge only with older groups |
| Competitor quotes in drafts | quoted brand endorsements | only questions and pain points |

## Limits and next steps

- Gemini answers name no URLs, so cited sources come mostly from Exa.
- Groq answers can stop at the 2,000-token cap; a second Groq run on the same day is skipped (daily tokens).
- Groq's high WOW Skin Science count (13/25) needs a spot check.
- Reddit, ChatGPT and Perplexity are not measured.
- Exa costs about $0.63 a run. The $19 balance lasts about 30 weekly runs.
- Laptop runs stall when the Mac sleeps; use `caffeinate -i`. CI runners don't sleep.
- Insights in `config/insights.yaml` are written by hand, not generated.
- Next: a manual spot-check of 10 questions in ChatGPT and Perplexity, and a fuller README.
