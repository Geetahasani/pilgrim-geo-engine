-- postgres-only
-- 005: read-only access for the public dashboard (Supabase anon key).
-- Every table gets row level security. The anon/authenticated roles may only SELECT, and only the
-- columns the dashboard needs. The pipeline connects as the table owner, so RLS doesn't limit it.
-- Views use security_invoker, so they obey the same rules as the caller.

DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('REVOKE ALL ON public.%I FROM anon, authenticated', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['runs', 'signals', 'question_groups', 'signal_groups', 'group_run_stats',
                           'sov_answers', 'sov_mentions', 'sov_citations', 'sov_results',
                           'content_drafts', 'insights'] LOOP
    EXECUTE format('CREATE POLICY "public read" ON public.%I FOR SELECT TO anon, authenticated USING (true)', t);
  END LOOP;
END $$;

-- Column-level read grants: no embeddings, centroids or raw provider payloads.
GRANT SELECT (id, kind, trigger, status, started_at, finished_at, stats, notes) ON runs TO anon, authenticated;
GRANT SELECT (id, source, url, title, text, community, published_at, date_estimated, signal_type)
  ON signals TO anon, authenticated;
GRANT SELECT (group_id, canonical_question, label, pilgrim_page_id, active, is_medical, medical_reason)
  ON question_groups TO anon, authenticated;
GRANT SELECT ON signal_groups, group_run_stats, sov_mentions, sov_citations, sov_results, content_drafts, insights
  TO anon, authenticated;
GRANT SELECT (id, run_id, run_date, model, question_id, question_text, repeat_idx, answer_text, grounded, error)
  ON sov_answers TO anon, authenticated;

-- Latest SoV per model (each model's most recent measuring run).
CREATE OR REPLACE VIEW v_latest_sov WITH (security_invoker = true) AS
SELECT r.run_id, r.run_date, r.model, r.brand, r.answers_mentioning, r.total_questions,
       ROUND(r.answers_mentioning::numeric / NULLIF(r.total_questions, 0), 4) AS share,
       r.spread, r.repeat_rates
FROM sov_results r
JOIN (SELECT model, MAX(run_id) AS run_id FROM sov_results GROUP BY model) l
  ON l.model = r.model AND l.run_id = r.run_id;

-- Full history for the trend chart.
CREATE OR REPLACE VIEW v_sov_over_time WITH (security_invoker = true) AS
SELECT r.run_id, r.run_date, r.model, r.brand, r.answers_mentioning, r.total_questions,
       ROUND(r.answers_mentioning::numeric / NULLIF(r.total_questions, 0), 4) AS share, r.spread
FROM sov_results r;

-- Groups ranked in the latest grouping run, with up to 3 example posts (one per source first).
CREATE OR REPLACE VIEW v_top_groups WITH (security_invoker = true) AS
WITH latest AS (SELECT MAX(run_id) AS run_id FROM group_run_stats)
SELECT s.run_id, s.rank, g.group_id, g.canonical_question AS question, g.label, s.mentions,
       ROUND(s.score::numeric, 2) AS score, s.latest_date, g.is_medical, g.medical_reason,
       (SELECT COALESCE(jsonb_agg(jsonb_build_object('url', e.url, 'source', e.source, 'title', e.title)
                                  ORDER BY e.rn, e.published_at DESC), '[]'::jsonb)
          FROM (SELECT sig.url, sig.source, sig.title, sig.published_at,
                       ROW_NUMBER() OVER (PARTITION BY sig.source ORDER BY sig.published_at DESC NULLS LAST) AS rn
                  FROM signal_groups sg JOIN signals sig ON sig.id = sg.signal_id
                 WHERE sg.group_id = g.group_id
                 ORDER BY rn, sig.published_at DESC NULLS LAST
                 LIMIT 3) e) AS examples
FROM group_run_stats s
JOIN latest ON latest.run_id = s.run_id
JOIN question_groups g ON g.group_id = s.group_id
WHERE g.active;

-- Domains cited in each model's latest answers. kind: opened (real citation) | named_in_answer.
CREATE OR REPLACE VIEW v_cited_domains WITH (security_invoker = true) AS
WITH latest AS (SELECT model, MAX(run_id) AS run_id FROM sov_answers GROUP BY model)
SELECT a.model, MAX(a.run_date) AS run_date, c.domain, c.kind,
       COUNT(*) AS citations,
       COUNT(DISTINCT a.question_id) AS questions,
       (c.domain = 'discoverpilgrim.com' OR c.domain LIKE '%.discoverpilgrim.com') AS is_pilgrim
FROM sov_citations c
JOIN sov_answers a ON a.id = c.answer_id
JOIN latest l ON l.model = a.model AND l.run_id = a.run_id
GROUP BY a.model, c.domain, c.kind;

-- Drafts from the latest content run, with the group they answer.
CREATE OR REPLACE VIEW v_content WITH (security_invoker = true) AS
SELECT d.id, d.run_id, d.group_id, g.canonical_question AS question, d.format, d.title, d.markdown,
       d.source_urls, d.pilgrim_urls, d.passed_claims_check, d.flagged_phrases, d.created_at
FROM content_drafts d
JOIN question_groups g ON g.group_id = d.group_id
WHERE d.run_id = (SELECT MAX(run_id) FROM content_drafts);

GRANT SELECT ON v_latest_sov, v_sov_over_time, v_top_groups, v_cited_domains, v_content TO anon, authenticated;
