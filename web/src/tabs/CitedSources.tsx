import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useMemo, useState } from "react";
import { useRows } from "../supabase";
import type { CitedDomain } from "../types";
import { Badge, Card, Status, Td, Th, axisTick, modelName, modelOrder, tooltipStyle } from "../ui";

const KIND = {
  opened: "Opened by the model (real citation)",
  named_in_answer: "Named in the answer text",
};

export default function CitedSources() {
  const q = useRows<CitedDomain>("v_cited_domains", "*", { column: "citations", ascending: false });
  const models = useMemo(() => [...new Set(q.data.map((r) => r.model))].sort(modelOrder), [q.data]);
  const [model, setModel] = useState("");
  const active = model || models[0] || "";
  const rows = q.data.filter((r) => r.model === active);
  const top = rows.slice(0, 15).map((r) => ({ ...r, label: r.domain }));
  const pilgrim = rows.filter((r) => r.is_pilgrim).reduce((n, r) => n + r.citations, 0);

  return (
    <div className="space-y-6">
      <Card
        title="Sources the AI answers cite"
        note={
          <>
            Which websites the models lean on when answering the buyer questions. <strong>Opened</strong> means the model
            fetched the page with its own search tool; <strong>named in answer</strong> means a site or URL was only written
            in the text. Gemini's free tier has no search grounding, so it cites nothing; Exa Answer searches the web and
            returns real sources.
          </>
        }
      >
        <Status {...q} />
        <div className="mb-4 flex flex-wrap gap-2">
          {models.map((m) => (
            <button key={m} onClick={() => setModel(m)}
              className={`rounded border px-2.5 py-1 text-sm ${m === active ? "border-ink font-medium" : "border-line text-muted"}`}>
              {modelName(m)}
            </button>
          ))}
        </div>
        {active && (
          <p className="mb-4 text-sm">
            Pilgrim's own site was cited <strong>{pilgrim}</strong> time{pilgrim === 1 ? "" : "s"} across{" "}
            {rows.reduce((n, r) => n + r.citations, 0)} citations.
          </p>
        )}
        {top.length > 0 && (
          <div style={{ height: top.length * 28 + 40 }} role="img" aria-label="Bar chart of most-cited domains">
            <ResponsiveContainer>
              <BarChart data={top} layout="vertical" margin={{ top: 0, right: 24, left: 8, bottom: 0 }} barCategoryGap={4}>
                <CartesianGrid horizontal={false} stroke="var(--line)" />
                <XAxis type="number" tick={axisTick} axisLine={false} tickLine={false} allowDecimals={false} />
                <YAxis type="category" dataKey="label" width={170} tick={axisTick} axisLine={false} tickLine={false} />
                <Tooltip {...tooltipStyle} cursor={{ fill: "var(--line)", opacity: 0.4 }}
                  formatter={(v, _n, item) => [`${v} citations on ${item.payload.questions} questions`, KIND[item.payload.kind as keyof typeof KIND]]} />
                <Bar dataKey="citations" isAnimationActive={false} radius={[0, 4, 4, 0]} maxBarSize={18}>
                  {top.map((r) => <Cell key={r.domain + r.kind} fill={r.is_pilgrim ? "var(--series-2)" : "var(--series-1)"} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        {top.some((r) => r.is_pilgrim) && (
          <p className="mt-2 flex items-center gap-2 text-xs text-muted">
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: "var(--series-2)" }} /> Pilgrim's site
            <span className="ml-3 inline-block h-2.5 w-2.5 rounded-sm" style={{ background: "var(--series-1)" }} /> Other sites
          </p>
        )}
      </Card>

      <Card title="All cited domains">
        <div className="max-h-[32rem] overflow-auto">
          <table className="w-full text-sm">
            <thead><tr><Th>Domain</Th><Th>How</Th><Th right>Citations</Th><Th right>Questions</Th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.domain + r.kind} className={r.is_pilgrim ? "font-semibold" : ""}>
                  <Td><a href={`https://${r.domain}`} target="_blank" rel="noreferrer">{r.domain}</a></Td>
                  <Td><Badge>{r.kind === "opened" ? "opened" : "named in answer"}</Badge></Td>
                  <Td right>{r.citations}</Td>
                  <Td right>{r.questions}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
