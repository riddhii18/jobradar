// Two tiny, dependency-free charts (a charting library would add ~100 kB for this page).
// Both draw one series in one colour, label values in text, show a native tooltip on
// hover/long-press, and come with a table view for screen readers.

import type { ReactNode } from "react";

export interface Bar {
  label: string;
  value: number;
  display?: string; // the text shown next to the bar (defaults to the value)
}

/** Horizontal bars with the label on the left and the value on the right. */
export function BarList({ items, max }: { items: Bar[]; max?: number }) {
  const top = max ?? Math.max(1, ...items.map((i) => i.value));
  return (
    <ul className="space-y-1.5">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-2 text-xs" title={`${item.label}: ${item.display ?? item.value}`}>
          <span className="w-28 shrink-0 truncate text-slate-600 dark:text-slate-400">{item.label}</span>
          <span className="h-3 flex-1">
            <span
              className="block h-3 rounded-r bg-sky-600 dark:bg-sky-400"
              style={{ width: `${Math.max(1, (item.value / top) * 100)}%` }}
            />
          </span>
          <span className="w-14 shrink-0 text-right tabular-nums">{item.display ?? item.value.toLocaleString()}</span>
        </li>
      ))}
    </ul>
  );
}

export interface Point {
  label: string; // x label, e.g. "#12"
  value: number;
  title: string; // tooltip text
}

/** Vertical bars over time (oldest left), one per run. */
export function ColumnChart({ points, summary, height = 96 }: { points: Point[]; summary: string; height?: number }) {
  const width = 300;
  const max = Math.max(1, ...points.map((p) => p.value));
  const slot = width / Math.max(1, points.length);
  const bar = Math.max(2, Math.min(24, slot - 2)); // 2px gap between bars
  return (
    <figure>
      <svg viewBox={`0 0 ${width} ${height + 14}`} className="w-full" role="img" aria-label={summary}>
        <line x1={0} x2={width} y1={height} y2={height} className="stroke-slate-300 dark:stroke-slate-700" strokeWidth={1} />
        {points.map((p, i) => {
          const h = (p.value / max) * (height - 4);
          const x = i * slot + (slot - bar) / 2;
          return (
            <g key={`${p.label}-${i}`}>
              <title>{p.title}</title>
              {/* a taller invisible hit area, so short bars are easy to hover or tap */}
              <rect x={i * slot} y={0} width={slot} height={height} fill="transparent" />
              <rect x={x} y={height - h} width={bar} height={Math.max(h, 1)} rx={Math.min(4, bar / 2)} className="fill-sky-600 dark:fill-sky-400" />
            </g>
          );
        })}
        {points.length > 0 && (
          <>
            <text x={0} y={height + 12} className="fill-slate-500 text-[10px]">{points[0].label}</text>
            <text x={width} y={height + 12} textAnchor="end" className="fill-slate-500 text-[10px]">{points[points.length - 1].label}</text>
          </>
        )}
      </svg>
      <figcaption className="sr-only">{summary}</figcaption>
    </figure>
  );
}

/** A collapsible table with the numbers behind a chart. */
export function TableView({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer text-slate-500">Table view</summary>
      <div className="mt-1 overflow-x-auto">
        <table className="w-full text-left tabular-nums">
          <thead>
            <tr>{head.map((h) => <th key={h} className="pr-3 font-medium text-slate-500">{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-slate-100 dark:border-slate-800">
                {r.map((c, j) => <td key={j} className="py-0.5 pr-3">{c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
