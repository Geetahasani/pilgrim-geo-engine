-- 004: brand-team insights shown on the dashboard. Synced from config/insights.yaml on every export.
CREATE TABLE IF NOT EXISTS insights (
  id          TEXT PRIMARY KEY,
  title       TEXT NOT NULL,
  detail      TEXT,
  evidence    JSONB,                       -- list of source URLs
  updated_at  TIMESTAMPTZ
);
