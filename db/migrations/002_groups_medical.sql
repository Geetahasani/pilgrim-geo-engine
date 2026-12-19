-- 002: medical flag on question groups (excluded from content drafts), and a marker on
-- signals so each signal is sent to the grouping LLM only once.
ALTER TABLE question_groups ADD COLUMN is_medical BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE question_groups ADD COLUMN medical_reason TEXT;
ALTER TABLE signals ADD COLUMN grouped_run_id BIGINT;
