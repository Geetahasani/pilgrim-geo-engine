# Build log

Decisions, trade-offs, what broke and why, in time order (times IST).

---

## 2026-12-18: Reddit access test

- Tested Reddit's public `.json` endpoints: **HTTP 403**. Reddit closed new API access requests on **Oct 31, 2026**.
- **Decision:** don't scrape or log in. Find Reddit threads through a **search API with `site:reddit.com` queries**, which stores URL, title, snippet and date. Add **YouTube Data API v3** comments as a second, official source. The source layer is pluggable (`src/geo/sources/`), so the official Reddit API can be added later if access opens again.

## 2026-12-19 00:20: Phase 0, plan and config

- **Search provider: Tavily, not Brave.** Brave's Search API now requires a credit card even for its free monthly credits, and reports say the zero-cost plan was dropped for new users in Feb 2026. That breaks the ₹0 / no-card rule. Tavily's free tier is 1,000 credits a month with no card, and one run uses about 20 credits. *(Superseded at 02:00: Tavily returns no Reddit results, so Exa is used instead.)*
- **Models (all free):** Gemini 2.5 Flash with Google Search grounding (primary, captures cited sources), Groq Llama 3.3 70B, and later Mistral Small. ChatGPT (`gpt-4o-mini`) and Perplexity `sonar` are already in `config/models.yaml` with `enabled: false`. To turn one on, add its key and set `enabled: true`. Models without a key are skipped with a log line.
- **Gemini grounding on the free tier is unclear.** Forum posts say Gemini 2.5 Flash includes about 1,500 grounded requests a day, while the 2026 pricing page lists grounding as unavailable on the free tier. **Mitigation:** try a grounded call first, fall back to ungrounded on 400/403/429, and store `grounded=false` so the dashboard can show it.
- **Prompt template (decided at the Phase 0 review):** only `I'm a shopper in India. {question}`. A first draft added "Please give me a practical answer, including specific products or brands…". **Removed**, because real shoppers don't add that nudge and it would inflate brand mentions for every brand. The aim is to measure what an assistant says on its own.
- **`run_date` format:** UTC timestamp with minute precision, e.g. `2026-12-19T10:32Z`. Two runs on the same day are then clearly different rows in `share_of_voice.csv`, not apparent duplicates.
- **Share-of-voice stability method:** each question is asked **3 times** per model at temperature 0.7, which is realistic sampling. A brand counts as mentioned for a question if it appears in **at least 2 of 3** repeats (majority vote). We also store each repeat's own share of voice and the **spread**, (max − min) / 2, which the dashboard shows as "±x pts".
- **Missing dates:** if a search result has no published date, `published_at` falls back to the first-seen time, with `date_estimated = TRUE`, so recency ranking stays honest and the flag can be shown.
- **Pilgrim pages:** six URLs were confirmed by search. For the rosemary shampoo and the hair masks we use on-site search URLs (`/search?q=rosemary+shampoo`, `/search?q=hair+mask`) because the exact product slugs weren't confirmed.
- **Priority:** build the must-have version end to end first (Tavily → clusters → `questions.csv`; SoV with Gemini and Groq → `share_of_voice.csv`; 3 drafts with a claims check; simple dashboard; Actions schedule). YouTube, Mistral, polish of stable IDs and extra dashboard tabs come after that.

## 2026-12-19 00:40: Phase 1, scaffolding

- **One schema for Postgres and SQLite.** Migrations are written in Postgres dialect, and `geo.db` rewrites `BIGSERIAL` / `JSONB` / `TIMESTAMPTZ` for SQLite when `DATABASE_URL` is unset, so development works offline. Migrations that start with `-- postgres-only` (views, RLS) are skipped on SQLite.
- **Embeddings are stored as JSON arrays, not pgvector.** There are a few hundred groups at most, so cosine matching in Python is fast and avoids a Postgres extension.
- **LLM calls use plain REST via `requests`, not vendor SDKs.** That means fewer dependencies, and Groq, Mistral, OpenAI and Perplexity all share one OpenAI-compatible client. Every call is paced (`min_seconds_between_calls`) and retried with exponential backoff and jitter on 429/5xx, honouring `Retry-After`.
- **Run tracking:** every pipeline run writes a `runs` row with per-step stats as JSON, so the Runs tab and the logs show counts. If a step fails, the run continues and is marked `partial`.
- **Grounding check** (`scripts/check_grounding.py`): see the next entry.

## 2026-12-19 01:10: Gemini model change and grounding result

- **What broke:** the first grounding check failed with **HTTP 404**: *"models/gemini-2.5-flash is no longer available to new users. Please update your code to use models/gemini-3.5-flash-lite."* Gemini 2.5 Flash has been retired for new free-tier keys.
- **How we chose a replacement:** called `GET /v1beta/models` with the key, then sent one tiny probe to each candidate:

  | Model | Result |
  |---|---|
  | `gemini-3.5-flash-lite` | 200, fast |
  | `gemini-3.1-flash-lite` | 200, about 3 s |
  | `gemini-3.5-flash` | 200, but about 52 s for "Say OK" (heavy thinking) |
  | `gemini-3.8-flash` | 200, about 56 s |
  | `gemini-flash-latest` | 503 (high demand) |
  | `gemini-embedding-001` / `-2` | 200, 3072 dimensions |

- **Decision:** `gemini-3.5-flash-lite` is the measured model and the utility LLM. The full Flash models work but are too slow at 75+ calls per run. Embeddings use `gemini-embedding-001` with `outputDimensionality: 768`, so stored vectors are about 4x smaller. It's the stable model, and similarity is cosine on normalised vectors.
- **Grounding result: not available on the free tier.** Every grounded call (`tools: [{google_search: {}}]`) returns **HTTP 429 RESOURCE_EXHAUSTED** ("You exceeded your current quota…"). That happened on both 3.5-flash-lite and 3.1-flash-lite, while ungrounded calls to the same models a few seconds earlier succeeded. So this is a zero grounding quota on the free tier, not ordinary rate limiting. It matches the pricing page, which lists grounding as unavailable on the free tier.
- **Effect and mitigation:**
  - Gemini answers are **ungrounded**, so they don't come with citation URLs. The pipeline still tries grounding each run, so it starts working automatically if the quota appears.
  - After the first refusal, the client switches grounding off for the rest of the run, which avoids five wasted retries on each of the 75 calls. Each answer stores `grounded=false` and the error.
  - The model label in the CSV is `gemini-3.5-flash-lite`. The "-grounded" suffix was dropped because it would mislead.
  - The *Cited sources* view needs another input. Options: URLs and domains the answer text names, or Perplexity Sonar (paid, ready in config, one key away). To decide at Phase 4.

## 2026-12-19 01:30: Grounding off by default, Groq Compound checked

- **Gemini is measured ungrounded.** Your own run of the grounding check confirmed the 429 on the very first grounded call, so the free tier gives zero grounding quota. In `config/models.yaml`, `grounding` is now a per-model flag, **`false` by default**, so runs don't waste time on refused calls and retries. Set it to `true` on a key with paid grounding. `scripts/check_grounding.py` still forces one grounded call so this can be rechecked at any time. The automatic switch-off stays as a safety net.
- **Groq Compound / Compound Mini (web search with sources): not possible.** Groq's docs list `groq/compound` and `groq/compound-mini` as **decommissioned on Sep 21, 2026**, with no replacement named. Requests to them are no longer supported. Skipped, as agreed, after a 10-minute check. A possible later alternative is Groq's built-in `browser_search` tool on GPT-OSS models; not investigated, as it's out of scope for the must-have version.
- **Cited sources tab: must-have.** *(Correction 02:20: this was briefly marked nice-to-have, but the brief's outcome explicitly includes "which sources the AI models cite", so it stays in scope.)* Plan for Phase 4: spend at most 10 minutes testing Groq's built-in `browser_search` tool on GPT-OSS (`openai/gpt-oss-120b` / `gpt-oss-20b`). If it returns source URLs on the free tier, add it as a measured model with real citations. Otherwise, extract domains and URLs named in the answer text, labelled **"named in answer"**, not "cited". Perplexity Sonar (paid) stays in config, disabled.

## 2026-12-19 02:00: Phase 2, Tavily can't find Reddit, so Exa

- **What broke:** Tavily returns **zero reddit.com results**. We tried `include_domains=["reddit.com"]` (with and without `time_range`), `www.reddit.com`, a `site:reddit.com` operator in the query, and a subreddit name in the query: all empty. An open query ("reddit hair fall shampoo recommendation India") returned only blogs, Quora and Instagram. Tavily doesn't appear to index Reddit. About 5 free credits were spent finding this out.
- Removed from code to keep it simple; only Exa is used.
- **Options considered:**
  - Google Custom Search JSON API: **closed to new customers** and shutting down on 2027-01-01.
  - Brave: needs a card.
  - Serper / SerpApi: they proxy Google results, a grey area against the "official / allowed access only" rule.
  - **Exa:** its own web index (like Brave), with free credits and reportedly no card.
- **Decision (yours):** **Exa** is the Reddit discovery provider. The `SearchProvider` base class stays, so another provider can be added later. We never touch reddit.com ourselves: we store only what Exa's API returns (URL, title, a text excerpt of up to 600 characters, published date).
- **Collector design (`geo.collect`):**
  - 20 queries: 15 topic queries plus one per subreddit. Exa is semantic, so queries are plain language, with no `OR` / `site:` operators.
  - Results are restricted to `reddit.com`. Only real thread URLs are kept, normalised to `https://www.reddit.com/r/<sub>/comments/<id>/<slug>/`. The old./m./no-www variants, query strings and comment permalinks all collapse to one URL, so the same thread is never counted twice.
  - A keyword relevance filter runs, then `INSERT … ON CONFLICT (url) DO NOTHING`. A known URL only gets `last_seen_run_id` updated, plus a real date if we'd estimated it before. Covered by tests.
  - Missing date: `published_at` is the first-seen time and `date_estimated = TRUE`.
  - Labelling: the utility LLM labels each new signal in batches of 25 as `question | pain_point | recommendation | other`. A heuristic takes over if the LLM fails or has no key. `other` is stored but won't be clustered.
  - Stats per run: API calls, results, non-thread URLs, off-topic dropped, new vs duplicate, dates estimated, LLM vs heuristic labels, Exa cost in dollars.
- **Repo:** pushed to https://github.com/Geetahasani/pilgrim-geo-engine (public).

## 2026-12-19 02:40: Phase 2, Exa can't reach Reddit either, so forums + YouTube

- **What broke (again):** Exa **also returns zero reddit.com results**. Even "Python programming language" with `includeDomains: ["reddit.com"]` gives 0 results at $0 cost, while the same key returns normal results for non-Reddit queries. Independent search indexes appear to exclude Reddit (Reddit licenses its data to Google / OpenAI and blocks other crawlers). Probing cost about $0.05 of Exa credit.
- **Reddit is unreachable through every compliant route we tried:** public `.json` (403), the official API (closed to new apps), Tavily (0 results) and Exa (0 results). Google Custom Search is closed to new customers. Brave needs a card. Serper / SerpApi proxy Google results, a grey area. `src/geo/sources/reddit.py` stays as a stub for official API access later.
- **Decision (yours): Exa over public forums + YouTube comments**, both within platform rules:
  - **Exa → forums:** `quora.com`, `mouthshut.com`, `indusladies.com`, `babychakra.com`. 15 plain-language queries per run, with no date filter, because most forum pages have no `publishedDate`.
  - **YouTube Data API v3 → comments**, now **must-have** (moved up from "after MVP"): 6 search terms × 5 videos (India, English, last 365 days) × up to 100 top-level comments. Comment URL: `watch?v=<id>&lc=<comment_id>`. A video with comments turned off (403) is skipped and logged, not counted as a failure.
  - URL normalisation (`sources/urls.py`): https, host without `www.` / `m.`, no query or fragment, no trailing slash. `m.mouthshut.com` and `www.mouthshut.com` collapse to one row.
- **First live runs (fresh SQLite):**

  | | Run 1 | Run 2 |
  |---|---|---|
  | Exa searches / results | 15 / 300 | 15 / 300 |
  | Exa cost | $0.255 | $0.255 |
  | YouTube comments (quota units) | 1,616 (630) | 1,616 (630) |
  | Off-topic dropped | 1,066 | 1,065 |
  | **New signals** | **807** | **18** |
  | **Already known (skipped)** | 0 | **790** |
  | Labelled by LLM | 807 | 18 |

  After two runs: 825 rows = 825 distinct URLs, so **no duplicates**. Run 2 added only new comments and threads. Label mix: 528 question, 165 recommendation, 80 pain point, 52 other. Sources: 564 YouTube, 192 Quora, 40 IndusLadies, 10 MouthShut.
- **Quality sample:** real Indian shopper voice, including Hinglish and Hindi ("Sir kya kalonji oil or olive oil kesa hair fall me", "Is minoxidil safe in pregnancy??", "Which shampoo is better for hair loss, Loreal or Tresemme?"). Embeddings are multilingual, and group names will be written in English.
- **Known issue for Phase 3:** 205 forum posts (mostly Quora) have no date, so they carry the first-seen time and would look artificially recent. Ranking must give `date_estimated` signals a neutral weight rather than full recency.
- **Cost:** Exa is about $0.26 a run (searches plus 600-character text excerpts). Free credit is roughly $10–20, enough for about 40+ weekly runs. If needed, cut `max_text_chars` to 300 or reduce the queries.
- Gemini returned occasional **HTTP 503 (high demand)** during labelling, absorbed by the backoff retries (max 2 retries needed).

## 2026-12-19 21:30: Phase 3, grouping questions into topics

- **Approach** (`geo.cluster`), incremental, so a weekly run only handles new posts:
  1. Embed each new signal once (Gemini `gemini-embedding-001`, 768 dims), cached in `signals.embedding`.
  2. Pre-cluster the new posts into small micro-clusters (agglomerative, cosine, about 5 posts each, at most 140).
  3. **Propose groups:** one call to the stronger `gemini-3.5-flash` turns the micro-clusters into specific, English-named questions with a `medical` flag. It sees the existing groups, so it doesn't duplicate them.
  4. **Assign:** `gemini-3.5-flash-lite` puts each post into exactly one group, or none, in batches of 40. This splits micro-clusters that mixed topics.
  5. **Fill gaps (round 2):** posts that fit nothing get one more proposal pass and are assigned only to those new groups.
  6. **Check coherence:** every new group with 15 or more posts is re-read by the LLM, which splits it if it mixes questions (the biggest part keeps the ID) or rewords the question to match the posts.
  7. **Stable IDs:** a new group whose post centroid is at least 0.88 cosine from a group made in an **earlier** run is merged into it. Groups from the same run aren't merged with each other, because the LLM already made them distinct.
  8. **Rank:** score = Σ 0.5^(age/90 days). **Undated posts get the median weight of dated posts**, so they look neither brand new nor ancient. A 2013 post scores about 0. The top 30 groups with 2 or more mentions go to `output/questions.csv`.
  9. **Example URLs:** up to 3, best-weighted first, taking the best of each source first so a forum and YouTube mix appears when both exist.
- **Result (run 9, first full run):** 773 groupable posts → **44 groups, 545 posts assigned (70.5%)**. The remaining 228 are mostly vague ("Sir hairfall ke liy kya kre"), off-topic or page boilerplate. 17 groups are flagged medical (pregnancy, minoxidil and finasteride dosing, PCOS, blood tests and so on) and will be skipped for content drafts.
- **What broke and the fixes:**
  - **Groq retired `llama-3.3-70b-versatile`** (HTTP 404, "model does not exist"). Groq's current list: `openai/gpt-oss-120b`, `gpt-oss-20b`, `qwen/qwen3.8-27b`. Switched the measured Groq model and the utility fallback to **`openai/gpt-oss-120b`**.
  - **JSON from Gemini was often malformed in shape:** a list wrapping the object, or two objects back to back. That silently cut the first taxonomy to 11 groups. `parse_json` now decodes every top-level value and merges them, with tests.
  - **A distance threshold made only 2 micro-clusters,** because hair-fall posts are all close in embedding space. Switched to a fixed cluster count.
  - **Centroid merging at 0.88 swallowed distinct groups** within one run (centroids of related topics reach about 0.98). Merging now only applies to groups from earlier runs.
  - **Catch-all groups:** the gap-filling round created vague buckets (for example "Can prescription medications cause hair fall?", which mixed minoxidil side-effect complaints with hair fall after COVID and dengue). The coherence check above came from that.
  - **Missing broad buyer question:** the first taxonomy made only brand-specific serum groups, not "Which hair growth serum works best?", Pilgrim's core question. The prompt now asks for broad buyer questions as well as specific ones. It's now #2 with 53 mentions.
  - **A wrongly flipped medical flag:** rewording the dandruff + hair-fall shampoo group (qg-0008) set `medical = true`, which would wrongly exclude a product-choice question from content. Rewording no longer changes the flag, and that one row was corrected by hand.
- **Runtime:**
  - The **first** full grouping run took **about 1.5 hours**. Round 1 took about 1.5 minutes; round 2 apparently stalled for about 1.5 hours with no retries logged, probably the laptop sleeping or a hung request, cause unconfirmed. Earlier attempts took 3–8 minutes, mostly LLM calls paced to the free-tier RPM, plus 429/503 backoff. The one-off `gemini-3.5-flash` call takes about 50 seconds.
  - **Weekly runs are short:** only new posts (dozens, not hundreds) are embedded and assigned, and new groups are proposed only when 15 or more posts fit no existing group.
- **Caveat for Phase 6/7:** this grouping lives in local SQLite. The scheduled runs will write to Supabase, so the first CI run will regroup from scratch there, with the same method but possibly slightly different wording and IDs.

## 2026-12-19 22:00: Phase 4, share of voice and sources

- **Method** (`geo.sov`):
  - Each measured model gets each of the 25 buyer questions **3 times** with the prompt `I'm a shopper in India. {question}`, which names no brand.
  - Every raw answer is stored in `sov_answers`, UNIQUE on run, model, question and repeat. Re-running the step for the same run only asks what's missing or failed.
  - A **brand counts for a question if it appears in at least 2 of the 3 answers** (majority vote).
  - A question is included only if at least 2 repeats succeeded.
  - `sov_results` also stores each repeat's own share of voice and the **spread = (max − min) / 2**, shown as "±x pts".
- **Brand detection** (`geo.brand_detect`):
  - Aliases match case-insensitively on word boundaries ("Mama Earth", "Derma Co", "WOW Skin").
  - Ambiguous words (Plum, WOW, Minimalist) count only with a product word within ±30 characters, e.g. "Plum shampoo" or "Minimalist 18% serum".
  - A bare ambiguous hit goes to a one-line LLM check.
  - A brand's own domain in the text also counts.
  - Position = the order brands are first named.
  - Tests cover "a plum every day", "Wow, that's a lot of hair fall", "a minimalist routine with fewer products" (all **not** mentions) and "pilgrimage" (word boundary).
  - Bug found by the tests: "product" and "brand" as context words made "a minimalist routine with fewer products" count as Minimalist. Those generic context words were removed and the window tightened from ±60 to ±30 characters.
- **Groq `browser_search` test (about 10 minutes):**
  - It **works on the free tier** and returns real sources: about 11–24 tool steps per answer (searches plus opened pages, e.g. stylesatlife.com, nykaa.com, zigzacmania.com) in 20–40 seconds.
  - **But it doesn't fit the free budget.** One search answer counts about 50k tokens against `gpt-oss-120b`'s **200,000 tokens per day** (HTTP 429: "tokens per day (TPD): Limit 200000, Used 199927"). That's about 4 search answers a day, against 75 needed per run.
  - **Decision:** the code path stays (`tools: [browser_search]` in `models.yaml`, parsing `executed_tools` into **opened** pages), but it's **off** on the free tier.
- **Second measured model:** Groq **`gpt-oss-120b` without tools**, `reasoning_effort: low`, about 2.3k tokens per answer, so 75 answers (about 172k tokens) fit inside one day's 200k budget. Paced at 20 seconds a call because of the 8k tokens/minute limit. The utility fallback moved to `qwen/qwen3.8-27b`, which has its own budget, so grouping and labelling never eat the measurement budget.
- **Cited sources (must-have), on the free tier:** both models answer without a search tool, so sources are the **URLs and domains written in the answer text**, stored as `kind = named_in_answer` and labelled that way on the dashboard. A model with a search tool (Groq on a paid tier, Perplexity Sonar) automatically stores `kind = opened` instead.
- **Fail fast on quota:** if a provider says to wait more than 5 minutes (a daily quota is used up), that model is skipped for the rest of the run instead of retrying all 75 calls. Its rows aren't counted (a question needs at least 2 good repeats), and the run is still recorded.
- **`share_of_voice.csv`** is merged, not overwritten: existing rows are kept, and rows from the DB are added or updated by (run_date, model, brand). History survives a DB rebuild (local SQLite → Supabase) and a re-export never duplicates rows.
- **First full run (run 11, Gemini only):** 75 of 75 answers, 0 failures, 3 retries on 503s, about 6 minutes. Groq waits for its daily budget to recover after the browser_search tests.

  | Brand | Questions where mentioned (≥2 of 3 repeats) | Per-repeat SoV | Spread |
  |---|---|---|---|
  | Minimalist | 14 / 25 (56%) | 52 / 60 / 52% | ±4 pts |
  | **Pilgrim** | **11 / 25 (44%)** | 40 / 36 / 44% | ±4 pts |
  | Mamaearth | 11 / 25 (44%) | 44 / 52 / 40% | ±6 pts |
  | Plum | 6 / 25 (24%) | 20 / 28 / 36% | ±8 pts |
  | WOW Skin Science | 2 / 25 (8%) | 8 / 12 / 8% | ±2 pts |
  | The Derma Co | 0 / 25 | 0 / 4 / 0% | ±2 pts |

  Spot checks: The Derma Co appears only once in 75 answers, so 0 is correct. The LLM-verified Minimalist hits are genuine ("brands like Minimalist, Pilgrim, Mamaearth"). The spread is small (±2–8 pts), so 3 repeats with a majority vote gives stable numbers.
- **Gemini names no URLs or domains** in its answers (0 "named in answer" sources in 75 answers). So on the free tier the Cited sources view will be thin for Gemini. This is a real limitation of ungrounded models, stated on the dashboard and in the README rather than hidden.

## 2026-12-19 22:15: Real citations from Exa /answer

- **Test (about 2 minutes):** Exa's `/answer` endpoint (same `EXA_API_KEY`) returns an answer plus the pages it was built from, with dates. It takes about 2 seconds a call and costs **$0.005 a call**, so a full run (75 calls) costs about **$0.38**, under the ~$1 limit. Added as the third measured model **`exa-answer`** (`src/geo/llm/exa.py`). Citations are stored as `kind = opened` (real sources). `[1][2]` markers are stripped before brand detection.
- **First run (run 12):** 75 of 75 answers, 0 failures, $0.375.

  | Brand | Mentioned (≥2 of 3) | Own site cited |
  |---|---|---|
  | Mamaearth | 3 / 25 | 0 |
  | Minimalist | 2 / 25 | 0 |
  | WOW Skin Science | 2 / 25 | 0 |
  | Pilgrim | 0 / 25 | 3 |
  | Plum, The Derma Co | 0 / 25 | 0 |

  Exa answers are short and cautious ("no single shampoo stops hair fall… see a dermatologist") and rarely name brands. That contrasts with Gemini (Pilgrim 11/25), which is why we measure more than one engine.
- **Most-cited domains** (all answers): apollopharmacy.in 48, amazon.in 36, traya.health 27, nykaa.com 21, lotusfemcare.com 21, vogue.in 18, manmatters.com 18, NIH/PMC 15, headandshoulders.co.in 15. These are pharmacies, marketplaces, D2C hair-loss brands' own content, and beauty media: the places Pilgrim's content needs to appear in, or match.
- **Budget:** Exa now pays for collection (about $0.26 a run) plus answers (about $0.38 a run), so about $0.64 a weekly run from free credits. Worth watching; it can be cut by lowering `max_text_chars` or the number of search queries.

## Plan for Phase 6: keep the existing data

- Rather than regrouping from scratch in Supabase, a **one-off script copies the local SQLite data into Supabase** (runs, signals with embeddings, question groups, signal↔group links, group stats, SoV answers, mentions, citations, results). Group IDs then stay identical to `output/questions.csv`, and the first scheduled run continues incrementally from there.

## 2026-12-19 22:45: Phase 5, content drafts and the claims check

- **Pilgrim URLs, verified:** direct requests to discoverpilgrim.com product pages return **HTTP 429** to automated clients (blog pages return 200). So we don't hit the site; product URLs were confirmed through search-engine results on the brand's domain. The on-site search links were replaced with real product pages: Spanish Rosemary shampoo (`/products/spanish-rosemary-biotin-anti-hairfall-shampoo`), Redensyl & Anagain shampoo and hair mask, plus the Spanish Rosemary collection. Each page in `config/pilgrim_pages.yaml` has a `facts` line (ingredients from its product page), and **drafts may state only those facts**: no invented results, percentages or prices.
- **Choosing what to write** (`geo.content.select_groups`):
  - Candidates are the top 20 ranked groups that are **not medical** and have 5 or more mentions.
  - One LLM call maps each group to relevant Pilgrim product or collection pages, to related fixed buyer questions, and to a preferred format.
  - **Priority = group score × (1 − Pilgrim's mention rate on the related buyer questions)** in each model's latest SoV run. Groups with no relevant Pilgrim product are dropped.
  - The top 3 get drafts with **distinct formats** (comparison, FAQ, blog section). A first version forced one of each format, which skipped the #2 serum group for a low-ranked rosemary-vs-minoxidil comparison, so formats are now assigned to the top 3 instead.
- **Drafting:** the stronger `gemini-3.5-flash` gets the question, 8 real posts (mixing forum and YouTube, **only questions and pain points**, since a first version quoted competitor BBlunt endorsements) and the product facts. Rules:
  - answer first, non-salesy, Pilgrim mentioned at most twice;
  - hedged wording only, no medicine doses, a dermatologist line;
  - compare ingredients, not competitor brands;
  - end with "What shoppers are asking": quoted posts with links, Hinglish translated.
- **Claims check** (`config/claims.yaml`):
  - Regex blocklist: cure, regrow/regrowth, stops/prevents/treats/reverses hair fall, guaranteed, 100%, clinically proven, proven to, permanent, miracle, no side effects, heal, FDA-approved.
  - A **required** dermatologist mention.
  - Verbatim shopper quotes (`>` lines), URLs and official product names ("Hair Regrowth Kit") are not checked.
  - A failing draft is regenerated once with the exact flagged lines. If it still fails it's stored with `passed_claims_check = false`, not exported, and the next candidate takes its slot.
  - Tests cover each pattern, hedged wording that passes, the required line, and quote/URL exemptions.
- **What the check caught:**
  - First drafts used "cure", "regrow" and "permanently" (shampoo FAQ).
  - "cure" (hard-water post).
  - The serum draft failed **twice** because its heading repeated the shopper's question word for word ("…best for **regrowing** hair…"). The prompt now requires shopper wording to be rephrased in titles and headings, and backups fill failed slots.
- **Final drafts (run 15): 3 of 3 passed on the first try** (`output/content/`):

  | Group | Question (mentions) | Format | Pilgrim pages linked | Pilgrim SoV on related buyer Qs |
  |---|---|---|---|---|
  | qg-0007 | Best anti-hair fall shampoo in India (66) | comparison of ingredient approaches | Redensyl & Anagain shampoo, Spanish Rosemary shampoo | 25% |
  | qg-0002 | Which hair growth serum is best for thinning hair (53) | FAQ | Advanced Hair Growth Serum, roll-on | 33% |
  | qg-0009 | Hair fall from hard or borewell water (22) | blog section | both shampoos | 0% |

  Each draft answers first, uses hedged wording, links verified product pages, recommends a dermatologist, and ends with 4 real shopper questions with links (Hinglish translated). Medical groups (minoxidil, finasteride, pregnancy, PCOS…) were never candidates.

## 2026-12-20 00:10: Age-suitability questions (your feedback)

- **Data:** posts asking whether a product suits a child or teen are **kept** in the signals and groups. Nothing filters them out. Examples: "Mam botique shampoo 12 year old girl use kar sakte hai kya" (can a 12-year-old use it?), "Meri beti ki age 7 year ki hai… hair fall bahut ho raha hai" (my 7-year-old daughter's hair fall), "I am 14 year old and my hairfall for 2 years", "I'm a teenager of age 15-16…".
- **Drafts:** quotes must be on the article's topic, so an age question doesn't land in, say, the "best anti-hair fall shampoo" comparison unless the article addresses it. Where relevant, a draft may add one line: *"Check the label for age guidance; for children, ask a paediatrician or dermatologist."* The claims check now also blocks "safe / suitable / gentle enough for kids / children / teens", because no product fact states age suitability.
- **Insight for the brand team** (`config/insights.yaml`, to be shown on the dashboard): shoppers ask whether products suit kids and teens, so **Pilgrim could state age guidance clearly on product pages and FAQs.**
- The current three drafts contain no age quotes and still pass, so they weren't regenerated. The new rules apply from the next run.

## 2026-12-20 00:40: Two draft fixes (your feedback)

- **Shampoo comparison:** the table had no medicine row, but the closing paragraph named minoxidil, and one cell compared rosemary to "standard treatments". Both are now plain hedged lines, plus "consult a dermatologist".
- **Hard-water draft:** removed "can clog hair follicles" and "the root cause of the issue". It now says only that mineral residue may cause dryness, buildup and breakage.
- I fixed both by hand-editing the files rather than spending LLM calls on regeneration. To stop them coming back:
  - the claims check now flags naming minoxidil or finasteride outside shopper quotes, and any "clog follicles/pores" claim;
  - the prompt says no medicine rows and only well-established causes.
- All three draft bodies pass the check.

## 2026-12-20 02:40: Phase 6, Supabase and the dashboard

- **Copy, not regroup.** `scripts/sqlite_to_supabase.py` copies every local table into Supabase:
  - It keeps all ids, so group ids match `questions.csv`.
  - It moves the id sequences past the copied rows.
  - It's safe to re-run (`ON CONFLICT DO NOTHING`; `--check` only compares counts).
  - Result: all 11 tables match (825 signals, 44 groups, 150 SoV answers, 600 citations, 15 runs…).
- **Connection string.** The value pasted from Supabase was the Prisma style (`?pgbouncer=true`, transaction pooler on port 6543), and its password contained a raw `@`. `db.py` now handles both:
  - it drops the Prisma-only option;
  - it percent-encodes the password;
  - it turns off prepared statements, which the transaction pooler can't hold.
- **Read-only public access** (`005_dashboard_views.sql`, Postgres only):
  - Every table has RLS on, with SELECT-only policies for the anon/publishable key, and column grants that hide embeddings, centroids and raw provider payloads.
  - The views (`v_latest_sov`, `v_sov_over_time`, `v_top_groups`, `v_cited_domains`, `v_content`) use `security_invoker`, so the same rules apply to them.
  - Checked through the public API with the anon key: views read fine, the `embedding` column is denied, insert is denied, and delete returns 401 with the row left in place.
- **Insights** live in `config/insights.yaml` and are synced into an `insights` table on every export. The dashboard shows them on the Questions tab.
- **Dashboard** (`web/`, React + Vite + TypeScript + Tailwind + Recharts). It loads without login. Tabs:
  - **Questions:** top 30 groups, medical flag, mixed-source examples.
  - **Share of voice:** grouped bars per brand and model with spread whiskers, a table, and a trend chart that appears from the second run.
  - **Cited sources:** top domains, "opened" vs "named in answer", Pilgrim's own site highlighted.
  - **Content:** the 3 drafts with claims-check status.
  - **Runs.**
- **Chart choices:**
  - Colours follow the model, not the rank, using the first 3 colourblind-safe palette slots.
  - Pilgrim is marked by a bold label, not a colour.
  - Every chart has a table view, and dark mode is supported.
- **Drafts in the database** for run 15 were updated to match today's hand-fixed files, so the dashboard and `output/content/` agree.
- **One gap:** the dashboard isn't on Vercel yet, because deploying needs the Vercel account.

## 2026-12-20 21:00: Phase 7, the weekly GitHub Actions run

- **Schedule:** `.github/workflows/weekly.yml` runs every **Monday at 15:30 UTC (21:00 India time)**, plus a manual "Run workflow" button.
  1. It checks that the 5 secrets are set (`DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `EXA_API_KEY`, `YOUTUBE_API_KEY`).
  2. It runs the tests, then `python -m geo.run --all`.
  3. It commits `output/` back as `github-actions[bot]`, and keeps `run.log` as an artifact for 30 days.
  4. If one step fails, the run is "partial" and the job still passes, so the other results are saved. The job fails only when every step fails.
  5. The job is limited to 150 minutes, and two runs never overlap.
- **Expected run:** about 45–75 minutes. Collection 1–3 min, grouping of new posts 2–10, share of voice ~35–40 (Groq is paced at one call per 20 s), drafts 5–25.
- **Exa credit:** about $0.63 a run ($0.26 search + $0.38 answers). The balance is $19 (user, 2026-12-20), so about 30 weekly runs, roughly 7 months.
- **Daily limits never fail the run.** A model is skipped for the rest of a run after 3 failures in a row, a "retry after" longer than 5 minutes, or 40 minutes in total.
- **No partial share-of-voice numbers.** A model's result is saved only if it answered at least 80% of the questions (20 of 25). Otherwise the run notes say "… skipped: only 8/25 questions answered", and nothing reaches the CSV or the dashboard. One full Groq run uses about 155k of its 200k daily tokens (about 2,100 per answer), so a second run the same day is skipped this way.
- **Drafts only change when a new one passes** (user rule):
  - If a topic's new draft fails the claims check, or the LLM errors, its previous draft stays in `output/content/`.
  - If fewer than 3 new drafts pass, earlier drafts fill the gap.
  - A `published` flag (migration 006) marks the live drafts, and the dashboard's Content tab shows exactly those (migration 007).
- **Small local test** (1 question, all 3 models, local SQLite): all 3 answered, the trigger was recorded as `workflow_dispatch`, and the status was `success`. Tests: 6 new ones for these rules (37 in total).
- **Mystery solved:** the test paused 15 minutes between two Groq calls with zero retries. The macOS power log shows **idle sleep from 20:36:47 to 20:51:49** (on battery). Run 9's unexplained 1.5-hour stall on Dec 19 was the same thing. GitHub's runners don't sleep. For long local runs, use `caffeinate -i python -m geo.run …`.
- **Limitation:** Groq answers often stop at the 2,000-token output cap. Raising it would use up Groq's daily tokens within one run, and brand names usually appear early in an answer, so it stays at 2,000.
