# Build log

Decisions, trade-offs, what broke and why, in time order (times IST).

---

## 2026-12-18: Reddit access test

- Tested Reddit's public `.json` endpoints: **HTTP 403**. Reddit closed new API access requests on **Oct 31, 2026**.
- **Decision:** don't scrape or log in. Find Reddit threads through a **search API with `site:reddit.com` queries**, which stores URL, title, snippet and date. Add **YouTube Data API v3** comments as a second, official source. The source layer is pluggable (`src/geo/sources/`), so the official Reddit API can be added later if access opens again.

## 2026-12-19 00:20: Phase 0, plan and config

- **Search provider: Tavily, not Brave.** Brave's Search API now requires a credit card even for its free monthly credits, and reports say the zero-cost plan was dropped for new users in Feb 2026. That breaks the ₹0 / no-card rule. Tavily's free tier is 1,000 credits a month with no card, and one run uses about 20 credits. The provider can be swapped in `config/sources.yaml` (tavily | serper | brave).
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
- **Grounding check** (`scripts/check_grounding.py`): *pending. GEMINI_API_KEY is not set yet.* The result will be recorded here.
