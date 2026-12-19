import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useState } from "react";
import { useRows } from "../supabase";
import type { Draft } from "../types";
import { Badge, Card, Status } from "../ui";

const FORMATS: Record<string, string> = { faq: "FAQ", comparison: "Comparison", blog_section: "Blog section" };

export default function Content() {
  const q = useRows<Draft>("v_content", "*", { column: "id" });
  const [pick, setPick] = useState<number | null>(null);
  const draft = q.data.find((d) => d.id === pick) ?? q.data[0];

  return (
    <div className="space-y-6">
      <Card
        title="Content drafts"
        note="Drafts for the top shopper questions where Pilgrim is least visible in AI answers. Every draft passes an
          automatic claims check (no cure / regrow / stop hair fall / guarantee claims, no medicine names, no child-safety
          claims, a dermatologist line is required). Drafts are a starting point for the content team, not final copy."
      >
        <Status {...q} />
        <div className="grid gap-3 md:grid-cols-3">
          {q.data.map((d) => (
            <button key={d.id} onClick={() => setPick(d.id)}
              className={`rounded-lg border p-3 text-left ${d.id === draft?.id ? "border-ink" : "border-line"}`}>
              <div className="flex flex-wrap gap-2">
                <Badge>{FORMATS[d.format] ?? d.format}</Badge>
                <Badge tone={d.passed_claims_check ? "good" : "bad"}>
                  {d.passed_claims_check ? "✓ claims check passed" : "✗ claims check failed"}
                </Badge>
              </div>
              <div className="mt-2 text-sm font-medium">{d.title}</div>
              <div className="mt-1 text-xs text-muted">{d.group_id}</div>
            </button>
          ))}
        </div>
      </Card>

      {draft && (
        <Card>
          <p className="text-sm text-muted">
            Answers the shopper question: <em>“{draft.question}”</em>
          </p>
          {!draft.passed_claims_check && draft.flagged_phrases && (
            <ul className="mt-2 text-sm text-bad">
              {draft.flagged_phrases.map((f, i) => <li key={i}>“{f.phrase}”: {f.why}</li>)}
            </ul>
          )}
          <article className="prose prose-sm mt-4 max-w-none overflow-x-auto dark:prose-invert">
            <Markdown remarkPlugins={[remarkGfm]} components={{ a: (p) => <a {...p} target="_blank" rel="noreferrer" /> }}>{draft.markdown}</Markdown>
          </article>
        </Card>
      )}
    </div>
  );
}
