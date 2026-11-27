import { useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import { age, scoreTone } from "../lib/format";
import type { EasyApplyHelp, JobStatus, TodoItem } from "../lib/types";
import { Button, Card, Chip, Empty, ErrorBox, Spinner, Toggle, inputClass } from "../components/ui";

/** LinkedIn jobs that aren't on any company board we know: I apply on LinkedIn myself.
 * The app prepares answers to copy; it never opens or automates LinkedIn. */
export default function LinkedInTodo() {
  const [showApplied, setShowApplied] = useState(false);
  const todo = useApi<TodoItem[]>(`/api/linkedin/todo${showApplied ? "?show_applied=true" : ""}`);

  const replace = (next: TodoItem) =>
    todo.setData((list) => list && list.map((i) => (i.job.id === next.job.id ? next : i)));

  return (
    <>
      <p className="mb-2 text-sm text-slate-600 dark:text-slate-400">
        LinkedIn jobs that aren’t on the company’s own job board, best match first. Jobs found on a
        board show up in the feed with the direct apply link instead.
      </p>
      <Toggle label="Show applied" checked={showApplied} onChange={setShowApplied} />
      <ErrorBox message={todo.error} />
      {todo.loading && !todo.data ? (
        <Spinner />
      ) : !todo.data?.length ? (
        <Empty>Nothing to do. LinkedIn alerts and shared links land here when needed.</Empty>
      ) : (
        <ul className="mt-2 space-y-3">
          {todo.data.map((item) => (
            <li key={item.job.id}>
              <TodoCard item={item} onChange={replace} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="ghost"
      className="shrink-0 px-2 py-1 text-xs"
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function TodoCard({ item, onChange }: { item: TodoItem; onChange: (i: TodoItem) => void }) {
  const { job } = item;
  const [open, setOpen] = useState(false);
  const [pasting, setPasting] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const score = item.score === null ? null : Math.round(item.score);
  const applied = item.status?.status === "applied";

  async function run(action: () => Promise<TodoItem>) {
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

  const prepare = () =>
    run(async () => {
      const helper = await api<EasyApplyHelp>(`/api/linkedin/todo/${job.id}/helper`, {
        method: "POST",
      });
      return { ...item, helper };
    });

  const toggleApplied = () =>
    run(async () => {
      if (applied) {
        await api(`/api/jobs/${job.id}/status`, { method: "DELETE" });
        return { ...item, status: null };
      }
      const status = await api<JobStatus>(`/api/jobs/${job.id}/status`, {
        method: "PUT",
        json: { status: "applied" },
      });
      return { ...item, status };
    });

  const paste = () =>
    run(async () => {
      const next = await api<TodoItem>(`/api/linkedin/todo/${job.id}/description`, {
        method: "POST",
        json: { text },
      });
      setPasting(false);
      setText("");
      return next;
    });

  return (
    <Card>
      <div className="flex items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold leading-tight">{job.title}</h3>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {job.company_name}
            {job.location && ` · ${job.location}`}
          </p>
          <p className="text-xs text-slate-500">
            {job.source === "linkedin_alert" ? "From an alert" : "Shared by me"} · {age(job.first_seen_at)}
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          {score !== null ? <Chip tone={scoreTone(score)}>{score}</Chip> : <Chip>not scored</Chip>}
          {item.provisional && <span className="text-[10px] text-slate-500">provisional</span>}
          {applied && <Chip tone="green">Applied</Chip>}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        {job.apply_url && (
          <a
            href={job.apply_url}
            target="_blank"
            rel="noreferrer"
            className="rounded-xl bg-sky-600 px-3 py-2 text-sm font-medium text-white"
          >
            Open on LinkedIn
          </a>
        )}
        <Button onClick={() => (item.helper ? setOpen(!open) : prepare().then(() => setOpen(true)))} disabled={busy}>
          {item.helper ? (open ? "Hide answers" : "Answers") : "Prepare answers"}
        </Button>
        <Button onClick={toggleApplied} disabled={busy}>
          {applied ? "Not applied" : "Mark applied"}
        </Button>
        <Button variant="ghost" onClick={() => setPasting(!pasting)} disabled={busy}>
          {job.snippet_only ? "Paste full description" : "Update description"}
        </Button>
      </div>
      <ErrorBox message={error} />

      {pasting && (
        <div className="mt-3 space-y-2">
          <textarea
            className={`${inputClass} min-h-40`}
            placeholder="Copy the job text from LinkedIn and paste it here: it gets scored again."
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <Button variant="primary" onClick={paste} disabled={busy || text.trim().length < 50}>
            {busy ? "Scoring…" : "Save and re-score"}
          </Button>
        </div>
      )}

      {open && item.helper && (
        <div className="mt-3 space-y-2 border-t border-slate-200 pt-3 dark:border-slate-800">
          <div className="flex items-start justify-between gap-2">
            <p className="text-sm">
              <span className="block text-xs font-semibold uppercase text-slate-500">Why I’m a fit</span>
              {item.helper.why_fit}
            </p>
            <CopyButton text={item.helper.why_fit} />
          </div>
          {item.helper.answers.map((a) => (
            <div key={a.question} className="flex items-start justify-between gap-2 text-sm">
              <p>
                <span className="block text-xs text-slate-500">{a.question}</span>
                {a.answer}
              </p>
              <CopyButton text={a.answer} />
            </div>
          ))}
          <p className="text-xs text-slate-500">Check each answer before you submit on LinkedIn.</p>
        </div>
      )}
    </Card>
  );
}
