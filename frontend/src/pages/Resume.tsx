import { useEffect, useState, type ChangeEvent } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/hooks";
import { splitList } from "../lib/format";
import type { Profile, Resume, SuggestedRole } from "../lib/types";
import { Button, Card, Chip, Empty, ErrorBox, PageHeader, Spinner, inputClass } from "../components/ui";

const LEVELS = ["intern", "new_grad", "junior", "mid", "senior", "staff_plus"];

const STATUS_TONE = { queued: "gray", parsing: "blue", parsed: "green", failed: "red" } as const;

export default function ResumePage() {
  const resumes = useApi<Resume[]>("/api/resumes");
  const suggested = useApi<SuggestedRole[]>("/api/feed/suggested-roles");
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const { reload } = resumes;
  const list = resumes.data ?? [];
  const pending = list.some((r) => r.status === "queued" || r.status === "parsing");

  // While the Resume Reader works in the background, check again every 3 seconds.
  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [pending, reload]);

  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    setUploading(true);
    setError(null);
    try {
      await api("/api/resumes", { method: "POST", body: form });
      reload();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setUploading(false);
    }
  }

  async function act(path: string) {
    setError(null);
    try {
      await api(path, { method: "POST" });
      reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const active = list.find((r) => r.is_active);

  return (
    <>
      <PageHeader
        title="Resume"
        action={
          <label className="cursor-pointer rounded-xl bg-sky-600 px-3 py-2 text-sm font-medium text-white">
            {uploading ? "Uploading…" : "Upload"}
            <input type="file" accept=".pdf,.docx" className="hidden" onChange={upload} />
          </label>
        }
      />
      <ErrorBox message={error ?? resumes.error} />
      {resumes.loading && !resumes.data && <Spinner />}
      {resumes.data && list.length === 0 && <Empty>Upload your master resume (PDF or DOCX).</Empty>}

      {active?.profile && (
        <ProfileEditor
          key={active.id}
          resume={active}
          suggested={suggested.data ?? []}
          onSaved={reload}
        />
      )}

      {list.length > 0 && (
        <Card className="mt-4">
          <h2 className="mb-2 font-semibold">Versions</h2>
          <ul className="divide-y divide-slate-200 dark:divide-slate-800">
            {list.map((r) => (
              <li key={r.id} className="flex items-center justify-between gap-2 py-2 text-sm">
                <div className="min-w-0">
                  <p className="truncate">
                    v{r.version} · {r.filename}
                  </p>
                  {r.error && <p className="text-xs text-rose-600">{r.error}</p>}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Chip tone={STATUS_TONE[r.status]}>{r.status}</Chip>
                  {r.is_active && <Chip tone="green">active</Chip>}
                  {r.status === "parsed" && !r.is_active && (
                    <Button variant="ghost" onClick={() => act(`/api/resumes/${r.id}/activate`)}>
                      Use
                    </Button>
                  )}
                  {r.status === "failed" && (
                    <Button variant="ghost" onClick={() => act(`/api/resumes/${r.id}/retry`)}>
                      Retry
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}

/** View the parsed profile and correct what the AI got wrong (saved as overrides). */
function ProfileEditor({
  resume,
  suggested,
  onSaved,
}: {
  resume: Resume;
  suggested: SuggestedRole[];
  onSaved: () => void;
}) {
  const p = resume.profile as Profile;
  const [level, setLevel] = useState(p.level);
  const [years, setYears] = useState(String(p.total_years_experience));
  const [targets, setTargets] = useState(p.target_roles.join(", "));
  const [related, setRelated] = useState(p.related_roles.join(", "));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setMessage(null);
    try {
      const overrides = {
        ...resume.overrides,
        level,
        total_years_experience: Number(years),
        target_roles: splitList(targets),
        related_roles: splitList(related),
      };
      await api(`/api/resumes/${resume.id}/overrides`, { method: "PUT", json: { overrides } });
      setMessage("Saved. The next run uses these.");
      onSaved();
    } catch (err) {
      setMessage((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const missing = suggested.filter(
    (s) => !splitList(targets).some((t) => t.toLowerCase() === s.role.toLowerCase()),
  );

  return (
    <Card>
      <h2 className="font-semibold">{p.contact.name ?? "Profile"}</h2>
      <p className="text-sm text-slate-500">
        {p.contact.location}
        {p.education[0] && ` · ${p.education[0].degree ?? ""} ${p.education[0].field ?? ""}, ${p.education[0].school}`}
        {p.education[0]?.grad_date && ` (${p.education[0].grad_date})`}
      </p>

      <div className="mt-3 grid grid-cols-2 gap-3">
        <label className="text-sm">
          Level
          <select className={inputClass} value={level} onChange={(e) => setLevel(e.target.value)}>
            {LEVELS.map((l) => (
              <option key={l} value={l}>
                {l.replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          Years of experience
          <input
            className={inputClass}
            type="number"
            min={0}
            max={60}
            step={0.5}
            value={years}
            onChange={(e) => setYears(e.target.value)}
          />
        </label>
      </div>
      <label className="mt-3 block text-sm">
        Target roles (comma-separated)
        <textarea className={inputClass} value={targets} onChange={(e) => setTargets(e.target.value)} />
      </label>
      {missing.length > 0 && (
        <div className="mt-1 flex flex-wrap gap-1">
          {missing.map((s) => (
            <button
              key={s.role}
              type="button"
              onClick={() => setTargets((t) => (t ? `${t}, ${s.role}` : s.role))}
              className="rounded-full bg-violet-100 px-2 py-0.5 text-xs text-violet-800 dark:bg-violet-900/50 dark:text-violet-200"
            >
              + {s.role} ({s.liked_ai_picks} 👍)
            </button>
          ))}
        </div>
      )}
      <label className="mt-3 block text-sm">
        Related roles the AI suggests
        <textarea className={inputClass} value={related} onChange={(e) => setRelated(e.target.value)} />
      </label>

      <h3 className="mt-4 text-sm font-semibold">Skills</h3>
      <div className="mt-1 space-y-1 text-sm">
        {Object.entries(p.skills).map(([group, skills]) => (
          <p key={group}>
            <span className="text-slate-500">{group}:</span> {skills.join(", ")}
          </p>
        ))}
      </div>

      <h3 className="mt-4 text-sm font-semibold">Experience</h3>
      <ul className="mt-1 space-y-1 text-sm">
        {p.experiences.map((x) => (
          <li key={`${x.company}-${x.title}-${x.start}`}>
            {x.title} · {x.company}{" "}
            <span className="text-slate-500">
              ({x.start ?? "?"} – {x.end ?? "now"}, {x.kind.replace("_", " ")})
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-4 flex items-center gap-3">
        <Button variant="primary" onClick={save} disabled={busy}>
          Save changes
        </Button>
        {message && <span className="text-sm text-slate-500">{message}</span>}
      </div>
    </Card>
  );
}
