-- 001_init.sql
-- Written in Postgres dialect. The migration runner rewrites a few types for SQLite
-- when DATABASE_URL is unset: BIGSERIAL PRIMARY KEY -> INTEGER PRIMARY KEY AUTOINCREMENT,
-- JSONB -> TEXT, TIMESTAMPTZ -> TEXT, BOOLEAN stays (SQLite accepts it).
-- Views + RLS live in a later, Postgres-only migration (Phase 6).

CREATE TABLE IF NOT EXISTS schema_migrations (
  version     TEXT PRIMARY KEY,
  applied_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per pipeline execution (weekly cron or manual).
CREATE TABLE IF NOT EXISTS runs (
  id           BIGSERIAL PRIMARY KEY,
  kind         TEXT NOT NULL,              -- all | collect | cluster | sov | content | export
  trigger      TEXT,                       -- schedule | workflow_dispatch | local
  status       TEXT NOT NULL DEFAULT 'running',  -- running | success | partial | failed
  started_at   TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at  TIMESTAMPTZ,
  stats        JSONB,                      -- per-step counts: new_signals, dupes_skipped, api_calls, failures
  notes        TEXT
);

-- Raw signals (Reddit threads via search API, YouTube comments, ...). URL is the dedupe key.
CREATE TABLE IF NOT EXISTS signals (
  id                 BIGSERIAL PRIMARY KEY,
  source             TEXT NOT NULL,        -- reddit_search | youtube | reddit_api
  url                TEXT NOT NULL UNIQUE, -- YouTube comments: watch?v=<id>&lc=<comment_id>
  title              TEXT,
  text               TEXT,                 -- snippet / comment body
  community          TEXT,                 -- subreddit or YouTube channel
  published_at       TIMESTAMPTZ,          -- falls back to first-seen time when the source gives no date
  date_estimated     BOOLEAN NOT NULL DEFAULT FALSE,  -- TRUE = published_at is the first-seen fallback
  signal_type        TEXT,                 -- question | pain_point | recommendation | other (filter result)
  first_seen_run_id  BIGINT REFERENCES runs(id),
  last_seen_run_id   BIGINT REFERENCES runs(id),
  embedding          JSONB,                -- float array; cached so we never re-embed
  raw_json           JSONB
);
CREATE INDEX IF NOT EXISTS idx_signals_published ON signals(published_at);
CREATE INDEX IF NOT EXISTS idx_signals_type ON signals(signal_type);

-- Question groups with ids that stay stable across runs (centroid matching, cos >= 0.85).
CREATE TABLE IF NOT EXISTS question_groups (
  group_id            TEXT PRIMARY KEY,    -- e.g. 'qg-0007', never reused
  canonical_question  TEXT NOT NULL,
  label               TEXT,                -- short topic label, e.g. 'Rosemary oil efficacy'
  centroid            JSONB NOT NULL,
  created_run_id      BIGINT REFERENCES runs(id),
  updated_run_id      BIGINT REFERENCES runs(id),
  pilgrim_page_id     TEXT,                -- best-matching page from pilgrim_pages.yaml (nullable)
  active              BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS signal_groups (
  signal_id  BIGINT NOT NULL REFERENCES signals(id),
  group_id   TEXT   NOT NULL REFERENCES question_groups(group_id),
  PRIMARY KEY (signal_id, group_id)
);

-- Per-run snapshot of each group's rank (trend line on dashboard, recency-weighted score).
CREATE TABLE IF NOT EXISTS group_run_stats (
  run_id       BIGINT NOT NULL REFERENCES runs(id),
  group_id     TEXT   NOT NULL REFERENCES question_groups(group_id),
  mentions     INTEGER NOT NULL,
  score        DOUBLE PRECISION NOT NULL,  -- sum(exp(-ln2 * age_days / 90))
  rank         INTEGER NOT NULL,
  latest_date  TIMESTAMPTZ,
  PRIMARY KEY (run_id, group_id)
);

-- Every raw AI answer is cached. A crashed run resumes without re-asking.
CREATE TABLE IF NOT EXISTS sov_answers (
  id             BIGSERIAL PRIMARY KEY,
  run_id         BIGINT NOT NULL REFERENCES runs(id),
  run_date       TEXT NOT NULL,            -- UTC timestamp, e.g. 2026-12-19T10:32Z
  model          TEXT NOT NULL,            -- models.yaml id
  question_id    TEXT NOT NULL,            -- buyer_questions.yaml id
  question_text  TEXT NOT NULL,
  repeat_idx     INTEGER NOT NULL,         -- 0..2
  answer_text    TEXT,
  grounded       BOOLEAN NOT NULL DEFAULT FALSE,
  cited_urls     JSONB,                    -- list of {url, title, domain}
  error          TEXT,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (run_id, model, question_id, repeat_idx)
);

CREATE TABLE IF NOT EXISTS sov_mentions (
  answer_id   BIGINT NOT NULL REFERENCES sov_answers(id),
  brand       TEXT NOT NULL,
  mentioned   BOOLEAN NOT NULL,
  position    INTEGER,                     -- 1 = first brand named in the answer
  method      TEXT,                        -- regex | regex+context | llm_verified
  cited       BOOLEAN NOT NULL DEFAULT FALSE,  -- brand's own domain among cited_urls
  PRIMARY KEY (answer_id, brand)
);

-- Flattened citations for the "Cited sources" tab.
CREATE TABLE IF NOT EXISTS sov_citations (
  answer_id  BIGINT NOT NULL REFERENCES sov_answers(id),
  url        TEXT NOT NULL,
  domain     TEXT NOT NULL,
  title      TEXT,
  PRIMARY KEY (answer_id, url)
);

-- Aggregate per (run, model, brand) -> share_of_voice.csv.
CREATE TABLE IF NOT EXISTS sov_results (
  run_id               BIGINT NOT NULL REFERENCES runs(id),
  run_date             TEXT NOT NULL,      -- UTC timestamp, e.g. 2026-12-19T10:32Z
  model                TEXT NOT NULL,
  brand                TEXT NOT NULL,
  answers_mentioning   INTEGER NOT NULL,   -- questions where brand is in >= 2 of 3 repeats
  total_questions      INTEGER NOT NULL,
  repeat_rates         JSONB,              -- per-repeat SoV, e.g. [0.20, 0.24, 0.16]
  spread               DOUBLE PRECISION,   -- (max - min)/2 of repeat_rates -> "±x%"
  PRIMARY KEY (run_id, model, brand)
);

CREATE TABLE IF NOT EXISTS content_drafts (
  id                   BIGSERIAL PRIMARY KEY,
  group_id             TEXT NOT NULL REFERENCES question_groups(group_id),
  run_id               BIGINT NOT NULL REFERENCES runs(id),
  format               TEXT NOT NULL,      -- faq | blog_section | comparison
  title                TEXT,
  markdown             TEXT NOT NULL,
  source_urls          JSONB,
  pilgrim_urls         JSONB,
  passed_claims_check  BOOLEAN NOT NULL,
  flagged_phrases      JSONB,
  created_at           TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (group_id, run_id, format)
);
