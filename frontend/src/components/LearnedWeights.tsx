// Hand-set vs learned score weights, the model's plain-words explanation and "Retrain now".
// Used on Settings (with the on/off switch) and on Insights.

import { useState } from "react";
import { api } from "../lib/api";
import { pct, WEIGHT_PARTS } from "../lib/insights";
import type { Learning, Retrain } from "../lib/types";
import { Button, Chip, ErrorBox } from "./ui";

export function LearnedWeights({ learning, onChange }: { learning: Learning; onChange: (l: Learning) => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const model = learning.model;

  async function retrain() {
    setBusy(true);
    setError(null);
    try {
      const r = await api<Retrain>("/api/learning/retrain", { method: "POST" });
      setMessage(r.reason);
      onChange(r.learning);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="text-sm">
      <p className="mb-2 text-xs text-slate-500">
        Using <Chip tone={learning.active === "learned" ? "green" : "gray"}>{learning.active === "learned" ? "learned" : "hand-set"}</Chip>{" "}
        weights · {learning.ratings} ratings
        {!model && ` (training starts at ${learning.min_ratings})`}
        {model && ` · retrains nightly after ${learning.retrain_after} new (${learning.new_since_model} so far)`}
      </p>
      <table className="w-full text-left tabular-nums">
        <thead className="text-xs text-slate-500">
          <tr>
            <th className="font-medium">Part</th>
            <th className="font-medium">Hand-set</th>
            <th className="font-medium">Learned</th>
          </tr>
        </thead>
        <tbody>
          {WEIGHT_PARTS.map(([key, name]) => (
            <tr key={key} className="border-t border-slate-100 dark:border-slate-800">
              <td className="py-1">{name}</td>
              <td>{pct(learning.hand_weights[key])}</td>
              <td>{learning.learned_weights ? pct(learning.learned_weights[key]) : "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {model && (
        <p className="mt-2 text-xs text-slate-500">
          {model.accepted ? "✓ Accepted: " : "✗ Not used: "}
          {model.reason}. Trained {new Date(model.trained_at).toLocaleDateString()} on {model.n_train} older ratings,
          checked on the newest {model.n_val}.
        </p>
      )}
      {learning.explanation.length > 0 && (
        <>
          <h3 className="mt-3 font-medium">What matters to you</h3>
          <ul className="mt-1 space-y-0.5 text-xs">
            {learning.explanation.map((e) => (
              <li key={e.feature}>
                <span aria-hidden>{e.direction === "up" ? "▲ " : "▼ "}</span>
                {e.text}
              </li>
            ))}
          </ul>
        </>
      )}
      <Button className="mt-3" onClick={retrain} disabled={busy}>
        {busy ? "Training…" : "Retrain now"}
      </Button>
      {message && <p className="mt-1 text-xs text-slate-500">{message}</p>}
      <ErrorBox message={error} />
    </div>
  );
}
