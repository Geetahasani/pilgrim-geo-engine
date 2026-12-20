-- 006: which drafts are live in output/content (and on the dashboard). A weekly run only replaces a draft
-- with a new one that passes the claims check; otherwise the previous draft stays published.
ALTER TABLE content_drafts ADD COLUMN published BOOLEAN NOT NULL DEFAULT FALSE;
UPDATE content_drafts SET published = TRUE
 WHERE passed_claims_check AND run_id = (SELECT MAX(run_id) FROM content_drafts);
