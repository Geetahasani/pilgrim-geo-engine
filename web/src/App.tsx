import { useEffect, useState } from "react";
import { configured, countRows, useRows } from "./supabase";
import type { SovRow } from "./types";
import CitedSources from "./tabs/CitedSources";
import Content from "./tabs/Content";
import Questions from "./tabs/Questions";
import Runs from "./tabs/Runs";
import ShareOfVoice from "./tabs/ShareOfVoice";
import { modelName } from "./ui";

const TABS = [
  { id: "questions", label: "Questions", el: <Questions /> },
  { id: "sov", label: "Share of voice", el: <ShareOfVoice /> },
  { id: "sources", label: "Cited sources", el: <CitedSources /> },
  { id: "content", label: "Content", el: <Content /> },
  { id: "runs", label: "Runs", el: <Runs /> },
];

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface px-4 py-3">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-xs text-muted">{sub}</div>}
    </div>
  );
}

export default function App() {
  const initial = location.hash.slice(1);
  const [tab, setTab] = useState(TABS.some((t) => t.id === initial) ? initial : "questions");
  const [posts, setPosts] = useState<number | null>(null);
  const sov = useRows<SovRow>("v_latest_sov");
  useEffect(() => { countRows("signals").then(setPosts); }, []);
  useEffect(() => { history.replaceState(null, "", `#${tab}`); }, [tab]);

  const pilgrim = sov.data.filter((r) => r.brand === "Pilgrim").sort((a, b) => b.share - a.share);
  const lastRun = sov.data.map((r) => r.run_date).sort().at(-1);

  return (
    <div className="mx-auto max-w-6xl px-4 py-8">
      <header>
        <p className="text-sm text-muted">Pilgrim · hair fall &amp; hair growth · updated weekly</p>
        <h1 className="mt-1 text-2xl font-semibold">AI search visibility dashboard</h1>
        <p className="mt-2 max-w-3xl text-sm text-muted">
          What Indian shoppers ask about hair fall, how often AI answers recommend Pilgrim versus competitors, which sites
          those answers rely on, and draft content to close the gaps.
        </p>
      </header>

      {!configured && (
        <p className="mt-6 rounded border border-bad p-3 text-sm text-bad">
          Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY to load data.
        </p>
      )}

      <div className="mt-6 grid gap-3 sm:grid-cols-3">
        <Tile label="Shopper posts analysed" value={posts === null ? "–" : posts.toLocaleString("en-IN")} sub="forums + YouTube comments" />
        {pilgrim.map((r) => (
          <Tile key={r.model} label={`Pilgrim named · ${modelName(r.model)}`}
            value={`${r.answers_mentioning}/${r.total_questions}`} sub={`buyer questions · ±${Math.round((r.spread ?? 0) * 100)} pts`} />
        ))}
      </div>
      {lastRun && <p className="mt-2 text-xs text-muted">Latest measurement: {lastRun} (UTC)</p>}

      <nav className="mt-6 flex flex-wrap gap-1 border-b border-line" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === t.id ? "border-ink font-medium" : "border-transparent text-muted hover:text-ink"}`}>
            {t.label}
          </button>
        ))}
      </nav>
      <main className="mt-6">{TABS.find((t) => t.id === tab)?.el}</main>

      <footer className="mt-10 border-t border-line pt-4 text-xs text-muted">
        Data from official APIs only (Exa search, YouTube Data API, Gemini, Exa Answer). Read-only view of the weekly
        pipeline. Drafts contain no medical claims and always recommend consulting a dermatologist.
      </footer>
    </div>
  );
}
