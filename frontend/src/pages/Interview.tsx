import { useMemo, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { loadTopics, searchTopics } from "../lib/interview";
import { Empty, PageHeader, inputClass } from "../components/ui";

const TOPICS = loadTopics(); // bundled at build time from docs/interview/*.md

function Md({ children }: { children: string }) {
  return (
    <div className="prose-md text-sm leading-relaxed">
      <Markdown remarkPlugins={[remarkGfm]}>{children}</Markdown>
    </div>
  );
}

export default function Interview() {
  const [search, setSearch] = useState("");
  const topics = useMemo(() => searchTopics(TOPICS, search), [search]);
  const searching = search.trim() !== "";

  return (
    <>
      <PageHeader title="Interview prep" />
      <input
        className={`${inputClass} mb-4`}
        type="search"
        placeholder="Search questions and answers"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {topics.length === 0 && <Empty>Nothing matches “{search}”.</Empty>}
      <div className="space-y-3">
        {topics.map((t) => (
          // Searching opens every topic so the matches are visible.
          <details
            key={t.slug}
            open={searching}
            className="rounded-2xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900"
          >
            <summary className="cursor-pointer font-semibold">
              {t.title}
              <span className="ml-2 text-xs font-normal text-slate-500">
                {t.questions.length > 0 && `${t.questions.length} Q`}
              </span>
            </summary>
            {t.intro && <Md>{t.intro}</Md>}
            <div className="mt-2 space-y-2">
              {t.questions.map((q) => (
                <details key={q.question} open={searching} className="rounded-xl bg-slate-50 p-3 dark:bg-slate-800/60">
                  <summary className="cursor-pointer text-sm font-medium">{q.question}</summary>
                  <Md>{q.answer}</Md>
                </details>
              ))}
            </div>
          </details>
        ))}
      </div>
    </>
  );
}
