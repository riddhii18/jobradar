import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, query } from "../lib/api";
import { useApi } from "../lib/hooks";
import type { Schedule } from "../lib/types";
import { Button, Card, ErrorBox, PageHeader, Spinner, Toggle, inputClass } from "../components/ui";

const PRESETS = [
  ["Every morning (8:00)", "0 8 * * *"],
  ["Morning + evening", "0 8,18 * * *"],
  ["Every 6 hours", "0 */6 * * *"],
  ["Weekdays 9:00", "0 9 * * 1-5"],
] as const;

const fmt = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

export default function Schedules() {
  const schedules = useApi<Schedule[]>("/api/schedules");
  const navigate = useNavigate();
  const [name, setName] = useState("Daily");
  const [cron, setCron] = useState<string>(PRESETS[1][1]);
  const [tz, setTz] = useState(Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [preview, setPreview] = useState<string[]>([]);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Ask the server for the next run times whenever the cron text changes (it validates too).
  useEffect(() => {
    const timer = setTimeout(() => {
      api<string[]>(`/api/schedules/preview${query({ cron, tz, count: 3 })}`)
        .then((times) => {
          setPreview(times);
          setPreviewError(null);
        })
        .catch((e: Error) => {
          setPreview([]);
          setPreviewError(e.message);
        });
    }, 300);
    return () => clearTimeout(timer);
  }, [cron, tz]);

  async function create(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/api/schedules", { method: "POST", json: { name, cron, timezone: tz } });
      schedules.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function change(s: Schedule, method: "PATCH" | "DELETE", json?: Partial<Schedule>) {
    setError(null);
    try {
      await api(`/api/schedules/${s.id}`, { method, json });
      schedules.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function runNow() {
    setError(null);
    try {
      await api("/api/runs", { method: "POST", json: { scope: "all" } });
      navigate("/runs");
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <>
      <PageHeader title="Schedules" action={<Button variant="primary" onClick={runNow}>Run now</Button>} />
      <ErrorBox message={error ?? schedules.error} />
      {schedules.loading && !schedules.data && <Spinner />}
      <div className="space-y-3">
        {schedules.data?.map((s) => (
          <Card key={s.id}>
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="font-medium">{s.name}</p>
                <p className="font-mono text-xs text-slate-500">
                  {s.cron} · {s.timezone}
                </p>
                {s.last_run_at && <p className="text-xs text-slate-500">Last: {fmt(s.last_run_at)}</p>}
              </div>
              <div className="flex items-center gap-2">
                <Toggle label="" checked={s.enabled} onChange={(v) => change(s, "PATCH", { enabled: v })} />
                <Button variant="ghost" onClick={() => change(s, "DELETE")}>
                  Delete
                </Button>
              </div>
            </div>
          </Card>
        ))}
      </div>

      <Card className="mt-4">
        <h2 className="mb-2 font-semibold">New schedule</h2>
        <form onSubmit={create} className="space-y-2">
          <div className="flex flex-wrap gap-1">
            {PRESETS.map(([label, value]) => (
              <button
                key={value}
                type="button"
                onClick={() => setCron(value)}
                className={`rounded-full px-3 py-1 text-xs ${
                  cron === value ? "bg-sky-600 text-white" : "bg-slate-100 dark:bg-slate-800"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" required />
          <input
            className={`${inputClass} font-mono`}
            value={cron}
            onChange={(e) => setCron(e.target.value)}
            placeholder="minute hour day month weekday"
            required
          />
          <input className={inputClass} value={tz} onChange={(e) => setTz(e.target.value)} placeholder="Time zone" />
          <div className="text-xs text-slate-500">
            {previewError ? (
              <span className="text-rose-600">{previewError}</span>
            ) : (
              preview.length > 0 && <>Next runs: {preview.map(fmt).join(" · ")}</>
            )}
          </div>
          <Button variant="primary" disabled={!!previewError}>
            Add schedule
          </Button>
        </form>
      </Card>
    </>
  );
}
