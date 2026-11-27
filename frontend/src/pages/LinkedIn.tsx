import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import type { JobDetail } from "../lib/types";
import { Button, Card, ErrorBox, PageHeader, Segmented, inputClass } from "../components/ui";
import LinkedInTodo from "./LinkedInTodo";

interface LinkedInOut {
  job: JobDetail;
  requirements: string[];
}

type View = "todo" | "add";
const VIEWS = [
  ["todo", "To-do"],
  ["add", "Add a job"],
] as const;

/** The LinkedIn tab: the to-do list (jobs only on LinkedIn) and the add-a-job form. */
export default function LinkedIn() {
  const [view, setView] = useState<View>("todo");
  return (
    <>
      <PageHeader title="LinkedIn" />
      <div className="mb-3">
        <Segmented value={view} options={VIEWS} onChange={setView} />
      </div>
      {view === "todo" ? <LinkedInTodo /> : <AddJob />}
    </>
  );
}

/** Save a LinkedIn job: the link (only its job id is read; it is never fetched) + the text. */
function AddJob() {
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<LinkedInOut | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setSaved(await api<LinkedInOut>("/api/linkedin", { method: "POST", json: { url, text } }));
      setUrl("");
      setText("");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
        Paste the job link and the job text. JobRadar never opens LinkedIn; the AI reads the text
        you paste. On iPhone the Share Shortcut does this for you.
      </p>
      <form onSubmit={submit} className="space-y-3">
        <input
          className={inputClass}
          type="url"
          placeholder="https://www.linkedin.com/jobs/view/…"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          required
        />
        <textarea
          className={`${inputClass} min-h-48`}
          placeholder="Paste the full job description (at least a few lines)"
          value={text}
          onChange={(e) => setText(e.target.value)}
          minLength={50}
          required
        />
        <ErrorBox message={error} />
        <Button variant="primary" className="w-full py-3" disabled={busy}>
          {busy ? "Reading the job…" : "Save job"}
        </Button>
      </form>
      {saved && (
        <Card className="mt-4">
          <p className="text-sm text-emerald-700 dark:text-emerald-300">Saved</p>
          <Link to={`/jobs/${saved.job.id}`} className="font-semibold underline">
            {saved.job.title} at {saved.job.company_name}
          </Link>
          {saved.requirements.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-sm">
              {saved.requirements.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
          <p className="mt-2 text-xs text-slate-500">
            {saved.job.resolution === "matched"
              ? "Found on the company's own job board: the feed shows that posting, with its direct apply link."
              : "Not on a company board we know: it's on your LinkedIn to-do. It gets a score in the next run."}
          </p>
        </Card>
      )}
    </>
  );
}
