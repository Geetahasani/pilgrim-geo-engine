export type SovRow = {
  run_id: number; run_date: string; model: string; brand: string;
  answers_mentioning: number; total_questions: number; share: number; spread: number | null;
};
export type Group = {
  rank: number; group_id: string; question: string; label: string | null; mentions: number; score: number;
  latest_date: string | null; is_medical: boolean; medical_reason: string | null;
  examples: { url: string; source: string; title: string | null }[];
};
export type CitedDomain = {
  model: string; run_date: string; domain: string; kind: "opened" | "named_in_answer";
  citations: number; questions: number; is_pilgrim: boolean;
};
export type Draft = {
  id: number; run_id: number; group_id: string; question: string; format: string; title: string; markdown: string;
  source_urls: string[] | null; pilgrim_urls: string[] | null; passed_claims_check: boolean;
  flagged_phrases: { phrase: string; why: string; line: string }[] | null; created_at: string;
};
export type Run = {
  id: number; kind: string; trigger: string | null; status: string; started_at: string;
  finished_at: string | null; stats: Record<string, unknown> | null; notes: string | null;
};
export type Insight = { id: string; title: string; detail: string | null; evidence: string[] | null };
