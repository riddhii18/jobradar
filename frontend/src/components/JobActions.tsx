import { useState } from "react";
import { api } from "../lib/api";
import { FEEDBACK_REASONS } from "../lib/format";
import type { Feedback, FeedbackReason, FeedItem, JobStatus, JobStatusValue } from "../lib/types";
import { Button } from "./ui";

/** 👍/👎 (with a reason for 👎), Save, Applied, Hide and the apply link for one job.
 * Calls the API, then hands the updated item back to the list. */
export function JobActions({
  item,
  onChange,
}: {
  item: FeedItem;
  onChange: (item: FeedItem) => void;
}) {
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const jobId = item.job.id;
  const thumb = item.feedback?.thumb;

  async function run(action: () => Promise<FeedItem>) {
    setBusy(true);
    setError(null);
    try {
      onChange(await action());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const rate = (up: boolean, reason?: FeedbackReason) =>
    run(async () => {
      setPicking(false);
      const want = up ? "up" : "down";
      if (thumb === want && !reason) {
        await api(`/api/feedback/${jobId}`, { method: "DELETE" }); // tap again = undo
        return { ...item, feedback: null };
      }
      const feedback = await api<Feedback>("/api/feedback", {
        method: "POST",
        json: { job_id: jobId, thumb: want, reason: reason ?? null },
      });
      return { ...item, feedback };
    });

  const setStatus = (value: JobStatusValue) =>
    run(async () => {
      if (item.status?.status === value) {
        await api(`/api/jobs/${jobId}/status`, { method: "DELETE" });
        return { ...item, status: null };
      }
      const status = await api<JobStatus>(`/api/jobs/${jobId}/status`, {
        method: "PUT",
        json: { status: value },
      });
      return { ...item, status };
    });

  const active = (on: boolean) => (on ? "ring-2 ring-sky-500" : "");

  return (
    <div className="mt-3">
      <div className="flex flex-wrap gap-2">
        <Button
          aria-label="Thumbs up"
          disabled={busy}
          className={active(thumb === "up")}
          onClick={() => rate(true)}
        >
          👍
        </Button>
        <Button
          aria-label="Thumbs down"
          disabled={busy}
          className={active(thumb === "down")}
          onClick={() => (thumb === "down" ? rate(false) : setPicking((p) => !p))}
        >
          👎
        </Button>
        <Button
          disabled={busy}
          className={active(item.status?.status === "saved")}
          onClick={() => setStatus("saved")}
        >
          Save
        </Button>
        <Button
          disabled={busy}
          className={active(item.status?.status === "applied")}
          onClick={() => setStatus("applied")}
        >
          Applied
        </Button>
        <Button
          disabled={busy}
          className={active(item.status?.status === "hidden")}
          onClick={() => setStatus("hidden")}
        >
          {item.status?.status === "hidden" ? "Unhide" : "Hide"}
        </Button>
        {item.job.apply_url && (
          <a
            href={item.job.apply_url}
            target="_blank"
            rel="noopener noreferrer"
            className="rounded-xl bg-sky-600 px-3 py-2 text-sm font-medium text-white dark:bg-sky-500"
          >
            Apply ↗
          </a>
        )}
      </div>
      {picking && (
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Why not?">
          <span className="self-center text-xs text-slate-500">Why not?</span>
          {FEEDBACK_REASONS.map(([key, text]) => (
            <Button key={key} variant="ghost" className="border border-slate-300 dark:border-slate-700" onClick={() => rate(false, key)}>
              {text}
            </Button>
          ))}
        </div>
      )}
      {error && <p className="mt-2 text-xs text-rose-600">{error}</p>}
    </div>
  );
}
