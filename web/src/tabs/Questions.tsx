import { useState } from "react";
import { useRows } from "../supabase";
import type { Group, Insight } from "../types";
import { Badge, Card, SOURCE_NAMES, Status, Td, Th, fmtDate } from "../ui";

export default function Questions() {
  const groups = useRows<Group>("v_top_groups", "*", { column: "rank" });
  const insights = useRows<Insight>("insights");
  const [hideMedical, setHideMedical] = useState(false);
  const rows = groups.data.filter((g) => g.mentions >= 2 && !(hideMedical && g.is_medical)).slice(0, 30);
  const max = Math.max(1, ...rows.map((g) => g.mentions));

  return (
    <div className="space-y-6">
      {insights.data.map((i) => (
        <Card key={i.id}>
          <p className="text-xs font-medium uppercase tracking-wide text-muted">Insight for the brand team</p>
          <h2 className="mt-1 text-base font-semibold">{i.title}</h2>
          {i.detail && <p className="mt-2 text-sm leading-relaxed">{i.detail}</p>}
          {i.evidence && i.evidence.length > 0 && (
            <p className="mt-2 text-sm text-muted">
              Evidence:{" "}
              {i.evidence.map((u, n) => (
                <a key={u} href={u} target="_blank" rel="noreferrer" className="mr-2">post {n + 1}</a>
              ))}
            </p>
          )}
        </Card>
      ))}

      <Card
        title="Recurring shopper questions"
        note="Real questions from forums (Quora, MouthShut, IndusLadies, BabyChakra) and YouTube comments, grouped by topic.
          Ranked by a recency-weighted score (a post loses half its weight every 90 days), so old threads rank lower.
          Medical questions are flagged and never used for content."
      >
        <Status {...groups} />
        <label className="mb-3 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={hideMedical} onChange={(e) => setHideMedical(e.target.checked)} />
          Hide medical / prescription questions
        </label>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr>
                <Th right>#</Th><Th>Question</Th><Th>Mentions</Th><Th>Latest post</Th><Th>Examples</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((g) => (
                <tr key={g.group_id}>
                  <Td right className="text-muted">{g.rank}</Td>
                  <Td>
                    <div className="font-medium">{g.question}</div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-muted">
                      <span>{g.group_id}</span>
                      {g.is_medical && <Badge tone="bad">medical</Badge>}
                    </div>
                  </Td>
                  <Td>
                    <div className="flex items-center gap-2" title={`score ${g.score}`}>
                      <span className="w-8 text-right tabular-nums">{g.mentions}</span>
                      <span className="h-2 rounded-r" style={{ width: `${(g.mentions / max) * 80}px`, background: "var(--series-1)" }} />
                    </div>
                  </Td>
                  <Td className="whitespace-nowrap">{fmtDate(g.latest_date)}</Td>
                  <Td>
                    <div className="flex flex-col gap-0.5">
                      {g.examples.map((e) => (
                        <a key={e.url} href={e.url} target="_blank" rel="noreferrer" className="max-w-72 truncate" title={e.title ?? e.url}>
                          {SOURCE_NAMES[e.source] ?? e.source}: {e.title ?? e.url}
                        </a>
                      ))}
                    </div>
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
