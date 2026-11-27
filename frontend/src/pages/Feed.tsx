import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, query } from "../lib/api";
import { useApi } from "../lib/hooks";
import type { FeedItem, Page, SuggestedRole } from "../lib/types";
import { JobCard } from "../components/JobCard";
import { Button, Empty, ErrorBox, PageHeader, Segmented, Spinner, Toggle } from "../components/ui";

const TABS = [
  ["all", "All"],
  ["strong", "Strong"],
  ["possible", "Possible"],
  ["ai_pick", "AI picks"],
  ["stretch", "Stretch"],
  ["saved", "Saved"],
  ["applied", "Applied"],
] as const;
type Tab = (typeof TABS)[number][0];

/** Which /api/feed filter each tab uses. */
function tabParams(tab: Tab) {
  if (tab === "strong" || tab === "possible") return { label: tab };
  if (tab === "ai_pick" || tab === "stretch") return { flag: tab };
  if (tab === "saved" || tab === "applied") return { status: tab };
  return {};
}

const PAGE_SIZE = 20;

export default function Feed() {
  const [tab, setTab] = useState<Tab>("all");
  const [showHidden, setShowHidden] = useState(false);
  const [page, setPage] = useState(1);
  // Pages are appended for "Load more"; `key` says which request the list belongs to.
  const [list, setList] = useState({ key: "", items: [] as FeedItem[], total: 0 });
  const [error, setError] = useState<string | null>(null);
  const suggested = useApi<SuggestedRole[]>("/api/feed/suggested-roles");
  const path = `/api/feed${query({ ...tabParams(tab), show_hidden: showHidden, page, page_size: PAGE_SIZE })}`;
  const loading = list.key !== path && !error;
  const { items, total } = list;
  const setItems = (update: (prev: FeedItem[]) => FeedItem[]) =>
    setList((l) => ({ ...l, items: update(l.items) }));
  const setTotal = (update: (prev: number) => number) => setList((l) => ({ ...l, total: update(l.total) }));

  useEffect(() => {
    let cancelled = false;
    api<Page<FeedItem>>(path)
      .then((data) => {
        if (cancelled) return;
        setList((prev) => ({
          key: path,
          items: data.page === 1 ? data.items : [...prev.items, ...data.items],
          total: data.total,
        }));
        setError(null);
      })
      .catch((e: Error) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [path]);

  function changeTab(next: Tab) {
    setTab(next);
    setError(null);
    setPage(1);
  }

  function update(next: FeedItem) {
    // A job I hide leaves the list unless hidden jobs are shown.
    const gone = next.status?.status === "hidden" && !showHidden;
    setItems((prev) =>
      gone ? prev.filter((i) => i.job.id !== next.job.id) : prev.map((i) => (i.job.id === next.job.id ? next : i)),
    );
    if (gone) setTotal((t) => t - 1);
  }

  return (
    <>
      <PageHeader title="Feed" action={<span className="text-sm text-slate-500">{total} jobs</span>} />
      <Segmented value={tab} options={TABS} onChange={changeTab} small />
      <div className="mt-2">
        <Toggle
          label="Show hidden (with reasons)"
          checked={showHidden}
          onChange={(v) => {
            setShowHidden(v);
            setPage(1);
          }}
        />
      </div>

      {suggested.data && suggested.data.length > 0 && (
        <p className="my-2 rounded-xl bg-violet-50 p-3 text-sm text-violet-900 dark:bg-violet-950 dark:text-violet-200">
          You liked several AI picks for{" "}
          <strong>{suggested.data.map((s) => s.role).join(", ")}</strong>. Add to your target
          roles on the <Link to="/resume" className="underline">Resume</Link> page?
        </p>
      )}

      <ErrorBox message={error} />
      <div className="mt-3 space-y-3">
        {items.map((item) => (
          <JobCard key={item.job.id} item={item} onChange={update} />
        ))}
      </div>
      {loading && <Spinner />}
      {!loading && items.length === 0 && !error && (
        <Empty>
          No jobs here yet. Upload a <Link to="/resume" className="underline">resume</Link>, then
          start a run on the <Link to="/runs" className="underline">Runs</Link> tab.
        </Empty>
      )}
      {!loading && items.length < total && (
        <Button className="mt-4 w-full" onClick={() => setPage((p) => p + 1)}>
          Load more
        </Button>
      )}
    </>
  );
}
