import { Bar, BarChart, CartesianGrid, ErrorBar, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useMemo, useState } from "react";
import { useRows } from "../supabase";
import type { SovRow } from "../types";
import { Card, Status, Td, Th, axisTick, modelColor, modelName, modelOrder, tooltipStyle } from "../ui";

const PILGRIM = "Pilgrim";
const pct = (x: number) => Math.round(x * 100);

export default function ShareOfVoice() {
  const latest = useRows<SovRow>("v_latest_sov");
  const history = useRows<SovRow>("v_sov_over_time", "*", { column: "run_date" });

  const models = useMemo(() => [...new Set(latest.data.map((r) => r.model))].sort(modelOrder), [latest.data]);
  // Pilgrim first, then competitors by their average share across models.
  const brands = useMemo(() => {
    const avg = new Map<string, number>();
    latest.data.forEach((r) => avg.set(r.brand, (avg.get(r.brand) ?? 0) + r.share));
    return [...avg.keys()].sort((a, b) => (a === PILGRIM ? -1 : b === PILGRIM ? 1 : avg.get(b)! - avg.get(a)!));
  }, [latest.data]);

  const chartData = brands.map((brand) => {
    const row: Record<string, string | number | [number, number]> = { brand };
    for (const m of models) {
      const r = latest.data.find((x) => x.brand === brand && x.model === m);
      if (r) {
        row[m] = pct(r.share);
        row[`${m}_err`] = pct(r.spread ?? 0);
        row[`${m}_n`] = `${r.answers_mentioning}/${r.total_questions}`;
      }
    }
    return row;
  });

  return (
    <div className="space-y-6">
      <Card
        title="Share of voice in AI answers"
        note={
          <>
            Share of the 25 buyer questions where each AI answer names the brand. Each question is asked 3 times; a brand
            counts when it appears in at least 2 of the 3 answers. The whisker shows the spread across the 3 repeats.
            Prompt: <em>“I'm a shopper in India. {"{question}"}”</em>.
          </>
        }
      >
        <Status {...latest} />
        {!latest.loading && !latest.error && (
          <>
            <div className="h-80" role="img" aria-label="Grouped bar chart of share of voice by brand and AI model">
              <ResponsiveContainer>
                <BarChart data={chartData} barGap={2} barCategoryGap="22%" margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid vertical={false} stroke="var(--line)" />
                  <XAxis
                    dataKey="brand"
                    tick={(p) => (
                      <text x={p.x} y={Number(p.y) + 14} textAnchor="middle" fontSize={12}
                        fill={p.payload.value === PILGRIM ? "var(--ink)" : "var(--muted)"}
                        fontWeight={p.payload.value === PILGRIM ? 700 : 400}>
                        {p.payload.value}
                      </text>
                    )}
                    axisLine={{ stroke: "var(--line)" }} tickLine={false} interval={0}
                  />
                  <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} allowDataOverflow unit="%" tick={axisTick} axisLine={false} tickLine={false} />
                  <Tooltip
                    {...tooltipStyle}
                    cursor={{ fill: "var(--line)", opacity: 0.4 }}
                    formatter={(v, name, item) => {
                      const m = String(name);
                      return [`${v}% (${item.payload[`${m}_n`]} questions, ±${item.payload[`${m}_err`]} pts)`, modelName(m)];
                    }}
                  />
                  <Legend itemSorter={(i) => models.indexOf(String(i.dataKey))} formatter={(v) => <span style={{ color: "var(--ink)", fontSize: 13 }}>{modelName(String(v))}</span>} />
                  {models.map((m) => (
                    <Bar key={m} dataKey={m} fill={modelColor(m)} radius={[4, 4, 0, 0]} maxBarSize={28}
                      stroke="var(--surface)" strokeWidth={1} isAnimationActive={false}>
                      <ErrorBar dataKey={`${m}_err`} isAnimationActive={false} width={5} stroke="var(--ink)" strokeWidth={1.25} />
                    </Bar>
                  ))}
                </BarChart>
              </ResponsiveContainer>
            </div>
            <SovTable rows={latest.data} brands={brands} models={models} />
          </>
        )}
      </Card>
      <Trend rows={history.data} loading={history.loading} error={history.error} models={models} />
    </div>
  );
}

function SovTable({ rows, brands, models }: { rows: SovRow[]; brands: string[]; models: string[] }) {
  return (
    <div className="mt-6 overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr>
            <Th>Brand</Th>
            {models.map((m) => <Th key={m} right>{modelName(m)}</Th>)}
          </tr>
        </thead>
        <tbody>
          {brands.map((b) => (
            <tr key={b} className={b === PILGRIM ? "font-semibold" : ""}>
              <Td>{b}</Td>
              {models.map((m) => {
                const r = rows.find((x) => x.brand === b && x.model === m);
                return (
                  <Td key={m} right>
                    {r ? <>{r.answers_mentioning}/{r.total_questions} <span className="text-muted">(±{pct(r.spread ?? 0)} pts)</span></> : "–"}
                  </Td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-xs text-muted">
        Measured on {[...new Set(rows.map((r) => `${modelName(r.model)}: ${r.run_date}`))].join(" · ")} (UTC).
      </p>
    </div>
  );
}

function Trend({ rows, loading, error, models }: { rows: SovRow[]; loading: boolean; error: string | null; models: string[] }) {
  const [model, setModel] = useState<string>("");
  const active = model || models[0] || "";
  const runs = [...new Set(rows.filter((r) => r.model === active).map((r) => r.run_date))];
  const brands = [...new Set(rows.map((r) => r.brand))].sort((a, b) => (a === PILGRIM ? -1 : b === PILGRIM ? 1 : a.localeCompare(b)));
  const data = runs.map((d) => {
    const row: Record<string, string | number> = { run_date: d.slice(0, 10) };
    rows.filter((r) => r.model === active && r.run_date === d).forEach((r) => (row[r.brand] = pct(r.share)));
    return row;
  });

  return (
    <Card title="Share of voice over time" note="One point per weekly run, per brand, for the selected model.">
      <Status loading={loading} error={error} />
      <div className="mb-3 flex flex-wrap gap-2">
        {models.map((m) => (
          <button key={m} onClick={() => setModel(m)}
            className={`rounded border px-2.5 py-1 text-sm ${m === active ? "border-ink font-medium" : "border-line text-muted"}`}>
            {modelName(m)}
          </button>
        ))}
      </div>
      {runs.length < 2 ? (
        <p className="text-sm text-muted">
          Only one run so far for this model ({runs[0] ?? "none"}). The trend line appears after the next weekly run.
        </p>
      ) : (
        <div className="h-72">
          <ResponsiveContainer>
            <LineChart data={data} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--line)" />
              <XAxis dataKey="run_date" tick={axisTick} axisLine={{ stroke: "var(--line)" }} tickLine={false} />
              <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} allowDataOverflow unit="%" tick={axisTick} axisLine={false} tickLine={false} />
              <Tooltip {...tooltipStyle} formatter={(v, n) => [`${v}%`, n]} />
              <Legend formatter={(v) => <span style={{ color: "var(--ink)", fontSize: 13 }}>{v}</span>} />
              {brands.map((b, i) => (
                <Line key={b} dataKey={b} isAnimationActive={false} stroke={`var(--series-${i + 1})`} strokeWidth={b === PILGRIM ? 3 : 2}
                  dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: `var(--series-${i + 1})` }} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </Card>
  );
}
