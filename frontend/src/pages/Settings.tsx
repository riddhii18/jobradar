import { useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import { rebalance, splitList } from "../lib/format";
import type { DealBreakers, Learning, Mode, Settings, Strictness, Weights } from "../lib/types";
import { NotificationSettings } from "../components/NotificationSettings";
import { LearnedWeights } from "../components/LearnedWeights";
import { Button, Card, ErrorBox, PageHeader, Segmented, Spinner, Toggle, inputClass } from "../components/ui";

const MODES = [
  ["focused", "Focused"],
  ["balanced", "Balanced"],
  ["explore", "Explore"],
] as const;
// Mirrors stretch_years() in backend/app/agents/matcher/filters.py.
function modeHelp(mode: Mode, stretch: number): string {
  if (mode === "focused") return "Only close matches: no stretch, 5 exploration picks per run.";
  if (mode === "balanced") return `Stretch up to +${stretch} years, 10 exploration picks per run.`;
  return `Stretch up to +${stretch + 1} years, 20 exploration picks per run.`;
}
const STRICTNESS = [
  ["hard", "Hide"],
  ["soft", "Lower score"],
] as const;
const JOB_TYPES = [
  ["full_time", "Full-time"],
  ["part_time", "Part-time"],
  ["contract", "Contract"],
  ["internship", "Internship"],
] as const;
const WEIGHT_NAMES: [keyof Weights, string][] = [
  ["ai", "AI judge"],
  ["retrieval", "Retrieval + rerank"],
  ["freshness", "Freshness"],
  ["taste", "My taste"],
];

function Rule({
  title,
  strictness,
  onStrictness,
  children,
}: {
  title: string;
  strictness: Strictness;
  onStrictness: (s: Strictness) => void;
  children: ReactNode;
}) {
  return (
    <div className="border-t border-slate-200 py-3 first:border-0 dark:border-slate-800">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <div className="w-44">
          <Segmented value={strictness} options={STRICTNESS} onChange={onStrictness} small />
        </div>
      </div>
      {children}
    </div>
  );
}

export default function SettingsPage() {
  const loaded = useApi<Settings>("/api/settings");
  if (loaded.error) return <ErrorBox message={loaded.error} />;
  if (!loaded.data) return <Spinner />;
  return <SettingsForm initial={loaded.data} />;
}

function SettingsForm({ initial }: { initial: Settings }) {
  const [s, setS] = useState<Settings>(initial);
  const learning = useApi<Learning>("/api/learning");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const db = s.deal_breakers;

  /** Update one deal-breaker rule, e.g. rule("level", { stretch_years: 3 }). */
  function rule<K extends keyof DealBreakers>(key: K, patch: Partial<DealBreakers[K]>) {
    setS((prev) =>
      prev && {
        ...prev,
        deal_breakers: { ...prev.deal_breakers, [key]: { ...prev.deal_breakers[key], ...patch } },
      },
    );
  }

  async function save() {
    if (!s) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const saved = await api<Settings>("/api/settings", {
        method: "PATCH",
        json: {
          deal_breakers: s.deal_breakers,
          mode: s.mode,
          weights: s.weights,
          use_learned_weights: s.use_learned_weights,
        },
      });
      setS(saved);
      setMessage("Saved. Existing jobs are being re-checked.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Settings" />
      <Card>
        <h2 className="mb-2 font-semibold">Matching mode</h2>
        <Segmented value={s.mode} options={MODES} onChange={(mode) => setS({ ...s, mode })} />
        <p className="mt-2 text-sm text-slate-500">{modeHelp(s.mode, db.level.stretch_years)}</p>
      </Card>

      <Card className="mt-4">
        <h2 className="mb-1 font-semibold">Deal-breakers</h2>
        <p className="mb-2 text-xs text-slate-500">Each rule either hides a job or only lowers its score.</p>

        <Rule title="Level" strictness={db.level.strictness} onStrictness={(v) => rule("level", { strictness: v })}>
          <label className="flex items-center justify-between text-sm">
            Stretch up to +{db.level.stretch_years} years
            <input
              type="range"
              min={0}
              max={5}
              value={db.level.stretch_years}
              onChange={(e) => rule("level", { stretch_years: Number(e.target.value) })}
              className="w-40 accent-sky-600"
            />
          </label>
        </Rule>

        <Rule
          title="Job type"
          strictness={db.job_types.strictness}
          onStrictness={(v) => rule("job_types", { strictness: v })}
        >
          {JOB_TYPES.map(([key, text]) => (
            <Toggle
              key={key}
              label={text}
              checked={db.job_types.allowed.includes(key)}
              onChange={(on) =>
                rule("job_types", {
                  allowed: on
                    ? [...db.job_types.allowed, key]
                    : db.job_types.allowed.filter((t) => t !== key),
                })
              }
            />
          ))}
        </Rule>

        <Rule
          title="Location"
          strictness={db.location.strictness}
          onStrictness={(v) => rule("location", { strictness: v })}
        >
          <input
            className={inputClass}
            placeholder="Cities or states, comma-separated (empty = anywhere)"
            defaultValue={db.location.locations.join(", ")}
            onBlur={(e) => rule("location", { locations: splitList(e.target.value) })}
          />
          <Toggle label="Remote" checked={db.location.remote_ok} onChange={(v) => rule("location", { remote_ok: v })} />
          <Toggle label="Hybrid" checked={db.location.hybrid_ok} onChange={(v) => rule("location", { hybrid_ok: v })} />
          <Toggle label="Onsite" checked={db.location.onsite_ok} onChange={(v) => rule("location", { onsite_ok: v })} />
        </Rule>

        <Rule
          title="Visa sponsorship"
          strictness={db.sponsorship.strictness}
          onStrictness={(v) => rule("sponsorship", { strictness: v })}
        >
          <Toggle
            label="I need sponsorship"
            checked={db.sponsorship.needs_sponsorship}
            onChange={(v) => rule("sponsorship", { needs_sponsorship: v })}
          />
          <Toggle
            label="Keep jobs that don't mention it"
            checked={db.sponsorship.keep_unspecified}
            onChange={(v) => rule("sponsorship", { keep_unspecified: v })}
          />
        </Rule>

        <Rule
          title="Exclusions"
          strictness={db.exclusions.strictness}
          onStrictness={(v) => rule("exclusions", { strictness: v })}
        >
          <input
            className={`${inputClass} mb-2`}
            placeholder="Companies to skip, comma-separated"
            defaultValue={db.exclusions.companies.join(", ")}
            onBlur={(e) => rule("exclusions", { companies: splitList(e.target.value) })}
          />
          <input
            className={inputClass}
            placeholder="Keywords to skip, e.g. clearance, crypto"
            defaultValue={db.exclusions.keywords.join(", ")}
            onBlur={(e) => rule("exclusions", { keywords: splitList(e.target.value) })}
          />
        </Rule>
      </Card>

      <NotificationSettings initial={s.notifications} />

      <Card className="mt-4">
        <h2 className="mb-1 font-semibold">Score weights</h2>
        <p className="mb-2 text-xs text-slate-500">They always add up to 100%. These are the hand-set weights.</p>
        {WEIGHT_NAMES.map(([key, text]) => (
          <label key={key} className="flex items-center justify-between gap-3 py-1 text-sm">
            <span className="w-36">{text}</span>
            <input
              type="range"
              min={0}
              max={100}
              value={Math.round(s.weights[key] * 100)}
              onChange={(e) => setS({ ...s, weights: rebalance(s.weights, key, Number(e.target.value) / 100) })}
              className="flex-1 accent-sky-600"
            />
            <span className="w-10 text-right tabular-nums">{Math.round(s.weights[key] * 100)}%</span>
          </label>
        ))}
      </Card>

      <Card className="mt-4">
        <h2 className="mb-1 font-semibold">Learned weights</h2>
        <Toggle
          label="Use learned weights (when they rank better than mine)"
          checked={s.use_learned_weights}
          onChange={(v) => setS({ ...s, use_learned_weights: v })}
        />
        {learning.data && (
          <LearnedWeights learning={learning.data} onChange={(l) => learning.setData(() => l)} />
        )}
      </Card>

      <ErrorBox message={error} />
      <div className="sticky bottom-20 mt-4 flex items-center gap-3">
        <Button variant="primary" className="px-6 py-3" onClick={save} disabled={busy}>
          {busy ? "Saving…" : "Save settings"}
        </Button>
        {message && <span className="text-sm text-slate-500">{message}</span>}
      </div>
    </>
  );
}
