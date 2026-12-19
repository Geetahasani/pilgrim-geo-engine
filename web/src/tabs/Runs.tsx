import { useRows } from "../supabase";
import type { Run } from "../types";
import { Badge, Card, Status, Td, Th } from "../ui";

const tone = (s: string) => (s === "success" ? "good" : s === "failed" ? "bad" : "neutral");

function duration(a: string, b: string | null) {
  if (!b) return "–";
  const m = Math.round((new Date(b).getTime() - new Date(a).getTime()) / 60000);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** A short one-line summary of the step counters stored with each run. */
function summary(stats: Run["stats"]) {
  if (!stats) return "";
  const parts: string[] = [];
  for (const [step, v] of Object.entries(stats)) {
    if (v && typeof v === "object") {
      const nums = Object.entries(v as Record<string, unknown>)
        .filter(([, x]) => typeof x === "number")
        .slice(0, 3)
        .map(([k, x]) => `${k.replaceAll("_", " ")} ${x}`);
      if (nums.length) parts.push(`${step}: ${nums.join(", ")}`);
    }
  }
  return parts.join(" · ");
}

export default function Runs() {
  const q = useRows<Run>("runs", "id,kind,trigger,status,started_at,finished_at,stats,notes", { column: "id", ascending: false });
  return (
    <Card title="Pipeline runs" note="Every run of the weekly pipeline (scheduled, manual or local), with what each step did.">
      <Status {...q} />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr><Th right>Run</Th><Th>Started (UTC)</Th><Th>Steps</Th><Th>Trigger</Th><Th>Status</Th><Th>Took</Th><Th>Details</Th></tr></thead>
          <tbody>
            {q.data.map((r) => (
              <tr key={r.id}>
                <Td right>{r.id}</Td>
                <Td className="whitespace-nowrap">{r.started_at.slice(0, 16).replace("T", " ")}</Td>
                <Td>{r.kind}</Td>
                <Td>{r.trigger ?? "–"}</Td>
                <Td><Badge tone={tone(r.status)}>{r.status}</Badge></Td>
                <Td className="whitespace-nowrap">{duration(r.started_at, r.finished_at)}</Td>
                <Td className="text-xs text-muted">{[summary(r.stats), r.notes].filter(Boolean).join(" · ")}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
