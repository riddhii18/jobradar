"""Matching eval: precision@k and nDCG@k after each stage (retrieval, rerank, LLM, final).

Labels are a JSONL file, one job per line, for the active resume:
    {"job_id": 123, "relevant": true}     or graded 0-3:   {"job_id": 123, "grade": 2}

    uv run python -m scripts.eval_matching run labels.jsonl [--k 10] [--no-save]
    uv run python -m scripts.eval_matching run --from-feedback      # my 👍/👎 as labels
    uv run python -m scripts.eval_matching export-feedback labels.jsonl

Results are stored in `eval_runs` (shown on the Insights page) unless --no-save. The
metric code lives in app/evaluation.py, so the nightly task can use it too.
"""

import argparse
from pathlib import Path

from app.evaluation import DEFAULT_K, export_feedback, labels_from_feedback, load_labels, run_eval


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="evaluate the active resume's matches")
    run.add_argument("labels", type=Path, nargs="?", help="JSONL labels file")
    run.add_argument("--from-feedback", action="store_true", help="use my 👍/👎 as labels")
    run.add_argument("--k", type=int, default=DEFAULT_K)
    run.add_argument("--no-save", action="store_true", help="don't store in eval_runs")
    export = sub.add_parser("export-feedback", help="write my 👍/👎 as a labels file")
    export.add_argument("out", type=Path)
    args = parser.parse_args()

    from app.db import SessionLocal  # only needs the database when run for real

    with SessionLocal() as db:
        if args.command == "export-feedback":
            print(f"wrote {export_feedback(db, args.out)} labels to {args.out}")
            return
        if args.from_feedback:
            grades, source = labels_from_feedback(db), "feedback"
        elif args.labels:
            grades, source = load_labels(args.labels), args.labels.name
        else:
            parser.error("give a labels file or --from-feedback")
        result = run_eval(db, grades, source, args.k, save=not args.no_save)
        if result is None:
            print("nothing to evaluate (no labels, or no parsed resume)")
            return
        print(f"{result.n_labels} labels, {result.n_relevant} relevant, k={result.k}")
        for stage, m in result.metrics.items():
            print(
                f"{stage:<10} precision@{args.k} {m['precision']:.2f}  "
                f"nDCG@{args.k} {m['ndcg']:.2f}  ({m['scored']} scored)"
            )


if __name__ == "__main__":
    main()
