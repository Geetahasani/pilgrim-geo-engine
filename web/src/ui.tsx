import type { ReactNode } from "react";

export const MODEL_NAMES: Record<string, string> = {
  "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite",
  "exa-answer": "Exa Answer (web search)",
  "groq-gpt-oss-120b": "GPT-OSS 120B (Groq)",
  "mistral-small": "Mistral Small",
};
export const modelName = (id: string) => MODEL_NAMES[id] ?? id;

/** Fixed colour per model, never by rank, so a filter never repaints a series. */
const MODEL_SLOTS = ["gemini-3.5-flash-lite", "exa-answer", "groq-gpt-oss-120b", "mistral-small"];
export const modelOrder = (a: string, b: string) =>
  (MODEL_SLOTS.indexOf(a) + 1 || 99) - (MODEL_SLOTS.indexOf(b) + 1 || 99) || a.localeCompare(b);

export function modelColor(id: string): string {
  const i = MODEL_SLOTS.indexOf(id);
  return `var(--series-${i >= 0 ? i + 1 : 4})`;
}

export const SOURCE_NAMES: Record<string, string> = { forum_search: "Forum", youtube: "YouTube", reddit_api: "Reddit" };

export const fmtDate = (s: string | null) =>
  s ? new Date(s).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "–";

export function Card({ title, note, children }: { title?: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-line bg-surface p-5">
      {title && <h2 className="text-base font-semibold">{title}</h2>}
      {note && <p className="mt-1 text-sm text-muted">{note}</p>}
      <div className={title || note ? "mt-4" : ""}>{children}</div>
    </section>
  );
}

export function Status({ loading, error }: { loading: boolean; error: string | null }) {
  if (loading) return <p className="text-sm text-muted">Loading…</p>;
  if (error) return <p className="text-sm text-bad">Couldn't load data: {error}</p>;
  return null;
}

export function Badge({ tone = "neutral", children }: { tone?: "good" | "bad" | "neutral"; children: ReactNode }) {
  const cls = { good: "text-good border-good", bad: "text-bad border-bad", neutral: "text-muted border-line" }[tone];
  return <span className={`inline-block whitespace-nowrap rounded border px-1.5 py-0.5 text-xs ${cls}`}>{children}</span>;
}

export function Th({ children, right }: { children: ReactNode; right?: boolean }) {
  return <th className={`border-b border-line px-2 py-2 font-medium text-muted ${right ? "text-right" : "text-left"}`}>{children}</th>;
}
export function Td({ children, right, className = "" }: { children: ReactNode; right?: boolean; className?: string }) {
  return <td className={`border-b border-line px-2 py-2 align-top ${right ? "text-right tabular-nums" : ""} ${className}`}>{children}</td>;
}

/** Recharts tooltip styled with the page's surface and inks. */
export const tooltipStyle = {
  contentStyle: { background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 6, color: "var(--ink)", fontSize: 13 },
  labelStyle: { color: "var(--ink)", fontWeight: 600 },
  itemStyle: { color: "var(--ink)" },
};
export const axisTick = { fill: "var(--muted)", fontSize: 12 };
