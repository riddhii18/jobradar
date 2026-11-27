import { useState, type FormEvent } from "react";
import { api, query } from "../lib/api";
import { useApi } from "../lib/hooks";
import { ATS_NAMES, TIER_NAMES, age } from "../lib/format";
import type { CompaniesSummary, Company } from "../lib/types";
import { Button, Card, Chip, ErrorBox, PageHeader, Spinner, inputClass } from "../components/ui";

const VIA_NAMES: Record<string, string> = {
  seed: "seed list",
  manual: "added by me",
  commoncrawl: "Common Crawl",
  github: "GitHub list",
  aggregator: "job API",
  linkedin: "LinkedIn link",
};

export default function Companies() {
  const [search, setSearch] = useState("");
  const [ats, setAts] = useState("");
  const [tier, setTier] = useState("");
  const [via, setVia] = useState("");
  const companies = useApi<Company[]>(
    `/api/companies${query({ q: search, ats, tier, discovered_via: via })}`,
  );
  const summary = useApi<CompaniesSummary>("/api/companies/summary");
  const [url, setUrl] = useState("");
  const [custom, setCustom] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const json = custom ? { careers_url: url, name, custom_page: true } : { careers_url: url };
      await api<Company>("/api/companies", { method: "POST", json });
      setUrl("");
      setName("");
      companies.reload();
      summary.reload();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function update(c: Company, patch: Partial<Pick<Company, "enabled" | "watch">>) {
    setError(null);
    try {
      const saved = await api<Company>(`/api/companies/${c.id}`, { method: "PATCH", json: patch });
      companies.setData((list) => list && list.map((x) => (x.id === c.id ? saved : x)));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const list = companies.data ?? [];
  const s = summary.data;
  const pending = s?.discovery_queue.pending ?? 0;
  return (
    <>
      <PageHeader
        title="Companies"
        action={<span className="text-sm text-slate-500">{s ? s.total.toLocaleString() : list.length}</span>}
      />
      {s && (
        <p className="mb-3 text-xs text-slate-500">
          {s.enabled.toLocaleString()} polled:{" "}
          {[1, 2, 3].map((t) => `${s.by_tier[t] ?? 0} ${TIER_NAMES[t]}`).join(" · ")}
          {pending > 0 && ` · ${pending.toLocaleString()} found boards waiting to be checked`}
        </p>
      )}
      <form onSubmit={add} className="mb-3 space-y-2">
        <div className="flex gap-2">
          <input
            className={inputClass}
            placeholder={
              custom
                ? "https://company.com/careers"
                : "Job board URL (Greenhouse, Lever, Ashby, Workday, Workable…)"
            }
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            required
          />
          <Button variant="primary">Add</Button>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-400">
          <input
            type="checkbox"
            className="h-4 w-4 accent-sky-600"
            checked={custom}
            onChange={(e) => setCustom(e.target.checked)}
          />
          Custom careers page (no supported job board; read with a headless browser)
        </label>
        {custom && (
          <input
            className={inputClass}
            placeholder="Company name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
          />
        )}
      </form>
      <input
        className={`${inputClass} mb-2`}
        type="search"
        placeholder="Search companies"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <div className="mb-3 grid grid-cols-3 gap-2">
        <select className={inputClass} aria-label="ATS" value={ats} onChange={(e) => setAts(e.target.value)}>
          <option value="">Any ATS</option>
          {Object.entries(ATS_NAMES).map(([key, name]) => (
            <option key={key} value={key}>
              {name} {s?.by_ats[key] ? `(${s.by_ats[key]})` : ""}
            </option>
          ))}
        </select>
        <select className={inputClass} aria-label="Tier" value={tier} onChange={(e) => setTier(e.target.value)}>
          <option value="">Any tier</option>
          {[1, 2, 3].map((t) => (
            <option key={t} value={t}>
              Tier {t}: {TIER_NAMES[t]}
            </option>
          ))}
        </select>
        <select className={inputClass} aria-label="Found via" value={via} onChange={(e) => setVia(e.target.value)}>
          <option value="">Found anywhere</option>
          {Object.entries(VIA_NAMES).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <ErrorBox message={error ?? companies.error} />
      {companies.loading && !companies.data && <Spinner />}
      <Card className="p-0">
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {list.map((c) => (
            <li key={c.id} className="flex items-center gap-3 px-4 py-2.5">
              <div className="min-w-0 flex-1">
                <p className={`truncate font-medium ${c.enabled ? "" : "text-slate-400 line-through"}`}>
                  {c.watch && "★ "}
                  {c.name}
                </p>
                <p className="text-xs text-slate-500">
                  {ATS_NAMES[c.ats] ?? c.ats} · tier {c.tier} ({TIER_NAMES[c.tier] ?? "?"}) · via{" "}
                  {VIA_NAMES[c.discovered_via] ?? c.discovered_via}
                  {c.last_polled_at && ` · polled ${age(c.last_polled_at)} ago`}
                  {c.consecutive_failures > 0 && ` · ${c.consecutive_failures} failures`}
                </p>
              </div>
              {c.consecutive_failures > 0 && <Chip tone="red">failing</Chip>}
              <Button variant="ghost" aria-label="Favourite" onClick={() => update(c, { watch: !c.watch })}>
                {c.watch ? "★" : "☆"}
              </Button>
              <input
                type="checkbox"
                aria-label={`Poll ${c.name}`}
                className="h-5 w-5 accent-sky-600"
                checked={c.enabled}
                onChange={(e) => update(c, { enabled: e.target.checked })}
              />
            </li>
          ))}
        </ul>
      </Card>
      {list.length >= 500 && <p className="mt-2 text-xs text-slate-500">Showing the first 500; use the filters.</p>}
    </>
  );
}
