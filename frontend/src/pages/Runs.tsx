import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import { age, collectionStats, funnelSteps } from "../lib/format";
import type { AgentRun, Run } from "../lib/types";
import { Button, Card, Chip, Empty, ErrorBox, PageHeader, Spinner } from "../components/ui";

const ACTIVE = ["queued", "running", "finalizing", "matching"];
const TONE: Record<string, "green" | "red" | "blue"> = { succeeded: "green", failed: "red" };

function duration(run: Run) {
  if (!run.started_at) return "";
  const end = run.finished_at ? new Date(run.finished_at) : new Date();
  const secs = Math.round((end.getTime() - new Date(run.started_at).getTime()) / 1000);
  return secs < 120 ? `${secs}s` : `${Math.round(secs / 60)} min`;
}

export default function Runs() {
  const runs = useApi<Run[]>("/api/runs?limit=20");
  const [error, setError] = useState<string | null>(null);
  const { reload } = runs;
  const busy = runs.data?.some((r) => ACTIVE.includes(r.status)) ?? false;

  // Refresh every 5 seconds while a run is in progress.
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [busy, reload]);

  async function runNow() {
    setError(null);
    try {
      await api("/api/runs", { method: "POST", json: { scope: "all" } });
      reload();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <>
      <PageHeader
        title="Runs"
        action={
          <Button variant="primary" onClick={runNow} disabled={busy}>
            {busy ? "Running…" : "Run now"}
          </Button>
        }
      />
      <ErrorBox message={error ?? runs.error} />
      {runs.loading && !runs.data && <Spinner />}
      {runs.data?.length === 0 && <Empty>No runs yet. Tap Run now.</Empty>}
      <div className="space-y-3">
        {runs.data?.map((run) => <RunCard key={run.id} run={run} />)}
      </div>
    </>
  );
}

function RunCard({ run }: { run: Run }) {
  const [open, setOpen] = useState(false);
  const steps = funnelSteps(run.stats.funnel);
  const collected = collectionStats(run.stats);
  const max = Math.max(1, ...steps.map((s) => s.value));
  const budgetSkipped = run.stats.funnel?.judge_skipped_budget ?? 0;
  return (
    <Card>
      <div className="flex items-center justify-between">
        <p className="font-medium">
          Run #{run.id} <span className="text-sm font-normal text-slate-500">· {run.trigger}</span>
        </p>
        <Chip tone={TONE[run.status] ?? "blue"}>{run.status}</Chip>
      </div>
      <p className="text-xs text-slate-500">
        {age(run.created_at)} ago{duration(run) && ` · took ${duration(run)}`}
      </p>
      {run.error && <p className="mt-1 text-sm text-rose-600">{run.error}</p>}
      {collected.length > 0 && (
        <p className="mt-2 text-xs text-slate-500">
          {collected.map((s) => `${s.name} ${s.value.toLocaleString()}`).join(" · ")}
        </p>
      )}

      {steps.length > 0 && (
        <ul className="mt-3 space-y-1">
          {steps.map((s) => (
            <li key={s.name} className="flex items-center gap-2 text-xs">
              <span className="w-24 shrink-0 text-slate-500">{s.name}</span>
              <span className="h-3 rounded bg-sky-500/70" style={{ width: `${Math.max(2, (s.value / max) * 60)}%` }} />
              <span className="tabular-nums">{s.value.toLocaleString()}</span>
            </li>
          ))}
        </ul>
      )}
      {budgetSkipped > 0 && (
        <p className="mt-2 text-xs text-amber-600">{budgetSkipped} jobs not judged: LLM budget reached.</p>
      )}
      <Button variant="ghost" className="mt-2 -ml-3 text-xs" onClick={() => setOpen((o) => !o)}>
        {open ? "Hide agents" : "Agents ▾"}
      </Button>
      {open && <AgentList runId={run.id} />}
    </Card>
  );
}

function AgentList({ runId }: { runId: number }) {
  const agents = useApi<AgentRun[]>(`/api/runs/${runId}/agents`);
  if (agents.error) return <ErrorBox message={agents.error} />;
  if (!agents.data) return <Spinner />;
  const failed = agents.data.filter((a) => a.status === "failed");
  const stages = agents.data.filter((a) => a.status !== "failed" && !a.agent.startsWith("collector."));
  const ok = agents.data.length - failed.length - stages.length;
  return (
    <div className="mt-1 space-y-1 text-xs">
      {failed.map((a) => (
        <p key={a.id} className="text-rose-600">
          ✗ {a.agent} {a.target} — {a.error?.slice(0, 160)}
        </p>
      ))}
      {stages.map((a) => (
        <p key={a.id}>
          {a.status === "succeeded" ? "✓" : "…"} {a.agent}
          {a.items_in !== null && ` · ${a.items_in} → ${a.items_out ?? "?"}`}
          {a.duration_ms !== null && ` · ${(a.duration_ms / 1000).toFixed(1)}s`}
        </p>
      ))}
      <p className="text-slate-500">
        {ok} collectors OK, {failed.length} failed
      </p>
    </div>
  );
}
