-- 003: how a source was found for an answer:
--   opened          = page the model opened with its search tool while answering (real citation)
--   named_in_answer = URL/domain written in the answer text (model had no search tool)
ALTER TABLE sov_citations ADD COLUMN kind TEXT NOT NULL DEFAULT 'opened';
-- raw provider metadata per answer (finish reason, token usage, search results seen)
ALTER TABLE sov_answers ADD COLUMN raw_json JSONB;
