-- postgres-only
-- 007: the dashboard's Content tab shows the published drafts (they can come from different runs).
CREATE OR REPLACE VIEW v_content WITH (security_invoker = true) AS
SELECT d.id, d.run_id, d.group_id, g.canonical_question AS question, d.format, d.title, d.markdown,
       d.source_urls, d.pilgrim_urls, d.passed_claims_check, d.flagged_phrases, d.created_at
FROM content_drafts d
JOIN question_groups g ON g.group_id = d.group_id
WHERE d.published;
