// Insights (M9): is the matcher getting better, what does it cost, how big is the registry?

import type { ReactNode } from "react";
import { useApi } from "../lib/hooks";
import { formatDuration, funnelValue, pct, STAGE_NAMES, topCounts } from "../lib/insights";
import type { Insights as InsightsData, Learning } from "../lib/types";
import { BarList, ColumnChart, TableView } from "../components/charts";
import { LearnedWeights } from "../components/LearnedWeights";
import { Card, Empty, ErrorBox, PageHeader, Spinner } from "../components/ui";

const FUNNEL_KEYS = [
  ["fetched", "Fetched"],
  ["passed_filters", "Passed filters"],
  ["retrieved", "Retrieved"],
  ["reranked", "Reranked"],
  ["judged", "Judged"],
  ["strong", "Strong"],
  ["possible", "Possible"],
] as const;

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <Card className="mt-4">
      <h2 className="font-semibold">{title}</h2>
      {hint && <p className="mb-2 text-xs text-slate-500">{hint}</p>}
      {children}
    </Card>
  );
}

export default function Insights() {
  const { data, error, loading, setData } = useApi<InsightsData>("/api/insights?runs=20");
  if (error) return <ErrorBox message={error} />;
  if (loading && !data) return <Spinner />;
  if (!data) return null;

  const runs = data.runs.filter((r) => r.status === "succeeded" || r.status === "failed");
  const matched = runs.filter((r) => funnelValue(r, "passed_filters") > 0);
  const spendShare = data.spend.cap_usd > 0 ? data.spend.month_usd / data.spend.cap_usd : 0;
  const withRegistry = runs.filter((r) => r.registry_total !== null);
  const evalRun = data.eval;
  const setLearning = (learning: Learning) => setData((d) => d && { ...d, learning });

  return (
    <>
      <PageHeader title="Insights" />

      <Section title="Good matches per run" hint="Strong + Possible after each of the last runs (oldest left).">
        {matched.length === 0 ? (
          <Empty>No matching runs yet.</Empty>
        ) : (
          <>
            <ColumnChart
              summary={`Strong plus possible matches over the last ${matched.length} runs`}
              points={matched.map((r) => ({
                label: `#${r.id}`,
                value: funnelValue(r, "strong") + funnelValue(r, "possible"),
                title: `Run #${r.id}: ${funnelValue(r, "strong")} strong, ${funnelValue(r, "possible")} possible`,
              }))}
            />
            <TableView
              head={["Run", ...FUNNEL_KEYS.map(([, n]) => n)]}
              rows={matched.map((r) => [
                `#${r.id}`,
                ...FUNNEL_KEYS.map(([k]) => funnelValue(r, k).toLocaleString()),
              ])}
            />
          </>
        )}
      </Section>

      <Section
        title="Ranking quality"
        hint={
          evalRun
            ? `Precision@${evalRun.k}: share of the top ${evalRun.k} that is relevant. ${evalRun.n_labels} labels (${evalRun.n_relevant} relevant) from ${evalRun.source}, ${new Date(evalRun.created_at).toLocaleDateString()}.`
            : undefined
        }
      >
        {evalRun ? (
          <>
            <BarList
              max={1}
              items={STAGE_NAMES.map(([key, name]) => ({
                label: name,
                value: evalRun.metrics[key]?.precision ?? 0,
                display: pct(evalRun.metrics[key]?.precision),
              }))}
            />
            <TableView
              head={["Stage", "Precision", "nDCG", "Scored"]}
              rows={STAGE_NAMES.map(([key, name]) => {
                const m = evalRun.metrics[key];
                return [name, pct(m?.precision), pct(m?.ndcg), m?.scored ?? 0];
              })}
            />
          </>
        ) : (
          <Empty>No eval yet. Rate some jobs 👍/👎, then Retrain now (it also runs the eval).</Empty>
        )}
      </Section>

      <Section
        title="Score weights"
        hint="Learned from your 👍/👎 with a logistic regression; used only when they rank better."
      >
        <LearnedWeights learning={data.learning} onChange={setLearning} />
      </Section>

      <Section title="LLM spend this month">
        <p className="text-2xl font-semibold tabular-nums">
          ${data.spend.month_usd.toFixed(2)}{" "}
          <span className="text-sm font-normal text-slate-500">of ${data.spend.cap_usd.toFixed(2)} cap</span>
        </p>
        <div
          className="mt-2 h-2 rounded bg-slate-100 dark:bg-slate-800"
          role="meter"
          aria-valuemin={0}
          aria-valuemax={data.spend.cap_usd}
          aria-valuenow={data.spend.month_usd}
          aria-label="LLM spend against the monthly cap"
        >
          <div
            className={`h-2 rounded ${spendShare >= 0.8 ? "bg-amber-500" : "bg-sky-600 dark:bg-sky-400"}`}
            style={{ width: `${Math.min(100, spendShare * 100)}%` }}
          />
        </div>
        <p className="mt-1 text-xs text-slate-500">
          {data.spend.calls} calls ({data.spend.failed_calls} failed)
          {spendShare >= 0.8 && " · ⚠ near the cap"}
        </p>
      </Section>

      <Section
        title="Company registry"
        hint={`${data.registry.enabled.toLocaleString()} boards polled of ${data.registry.total.toLocaleString()} known.`}
      >
        <h3 className="mb-1 text-xs font-medium text-slate-500">By tier (1 every run, 2 daily, 3 weekly)</h3>
        <BarList
          items={Object.entries(data.registry.by_tier).map(([t, n]) => ({ label: `Tier ${t}`, value: n }))}
        />
        <h3 className="mt-3 mb-1 text-xs font-medium text-slate-500">By ATS</h3>
        <BarList items={topCounts(data.registry.by_ats).map(([k, n]) => ({ label: k, value: n }))} />
        <h3 className="mt-3 mb-1 text-xs font-medium text-slate-500">How they were found</h3>
        <BarList
          items={topCounts(data.registry.by_discovered_via).map(([k, n]) => ({ label: k, value: n }))}
        />
        {withRegistry.length > 1 && (
          <>
            <h3 className="mt-3 mb-1 text-xs font-medium text-slate-500">Boards polled, run by run</h3>
            <ColumnChart
              height={64}
              summary="Enabled boards after each run"
              points={withRegistry.map((r) => ({
                label: `#${r.id}`,
                value: r.registry_total ?? 0,
                title: `Run #${r.id}: ${r.registry_total} boards`,
              }))}
            />
          </>
        )}
      </Section>

      <Section title="Run durations" hint="Wall-clock time from start to finish (oldest left).">
        {runs.length === 0 ? (
          <Empty>No finished runs yet.</Empty>
        ) : (
          <>
            <ColumnChart
              height={64}
              summary={`Durations of the last ${runs.length} runs`}
              points={runs.map((r) => ({
                label: `#${r.id}`,
                value: r.duration_s ?? 0,
                title: `Run #${r.id} (${r.status}): ${formatDuration(r.duration_s)}`,
              }))}
            />
            <TableView
              head={["Run", "Status", "Duration"]}
              rows={runs.map((r) => [`#${r.id}`, r.status, formatDuration(r.duration_s)])}
            />
          </>
        )}
      </Section>
    </>
  );
}
