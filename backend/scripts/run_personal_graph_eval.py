#!/usr/bin/env python
"""
Evaluate the adaptive temporal personal knowledge graph.

    python backend/scripts/run_personal_graph_eval.py cases
    python backend/scripts/run_personal_graph_eval.py locomo --data LoCoMo/data/locomo10.json
    python backend/scripts/run_personal_graph_eval.py longmemeval --data longmemeval_s_cleaned.json

None needs an LLM or touches the app's database.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _bench_env  # noqa: E402,F401  (throwaway database for anything that imports the app)


def _print_cases(report: dict) -> None:
    systems = report["systems"]
    print(f"\n{report['split']}: {report['cases']} cases, "
          f"{next(iter(systems.values()))['questions']} questions")
    header = ["metric"] + list(systems)
    rows = [("accuracy", "accuracy"), ("stale answers", "stale_answer_rate"),
            ("evidence recall", "evidence_recall"), ("evidence precision", "evidence_precision"),
            ("faithfulness", "provenance_faithfulness"), ("latency ms", "latency_ms")]
    table = [[label] + [s[key] for s in systems.values()] for label, key in rows]
    for label, key in (("conflict", "conflict"), ("abstention", "abstention")):
        for part in ("precision", "recall"):
            table.append([f"{label} {part}"] + [s[key][part] for s in systems.values()])
    for category in sorted(next(iter(systems.values()))["accuracy_by_category"]):
        table.append([f"  {category}"] + [s["accuracy_by_category"][category] for s in systems.values()])
    for row in [header] + table:
        print(row[0].ljust(22) + "".join(("-" if v is None else str(v)).rjust(20) for v in row[1:]))


def _print_locomo(report: dict) -> None:
    for ranker, systems in report["recall"].items():
        print(f"\n[{ranker}] evidence recall, categories 1-4")
        for name, rows in systems.items():
            print(f"  {name:20s}" + "".join(f"  {k} {v['categories_1_to_4']}" for k, v in rows.items()))
        print(f"[{ranker}] temporal answer F1: {report['temporal_f1'][ranker]}")
    print("\ncost:", json.dumps(report["cost"], indent=1))


def _print_longmemeval(report: dict) -> None:
    for level in ("turn", "session"):
        print(f"\n[{level} level] {report['counted']} questions")
        for name, data in report["systems"].items():
            print(f"  {name:20s}" + "".join(f"  {m} {v}" for m, v in data[level]["overall"].items()))
    print("\nsession recall_all@5 by question type")
    for name, data in report["systems"].items():
        print(f"  {name:20s}", {t: v["recall_all@5"] for t, v in data["session"].items() if t != "overall"})
    print("\ncost:", json.dumps(report["cost"], indent=1))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    cases = commands.add_parser("cases", help="controlled cases: updates, corrections, conflicts...")
    cases.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    cases.add_argument("--no-distractors", action="store_true")
    cases.add_argument("--out", help="write the full report as JSON")
    locomo = commands.add_parser("locomo", help="LoCoMo retrieval and temporal questions")
    locomo.add_argument("--data", required=True, help="path to locomo10.json from a LoCoMo clone")
    locomo.add_argument("--embedding-model", default="", help="sentence-transformers model for dense retrieval")
    locomo.add_argument("--limit-samples", type=int, default=0)
    locomo.add_argument("--out", help="write the full report as JSON")
    lme = commands.add_parser("longmemeval", help="LongMemEval turn-level retrieval")
    lme.add_argument("--data", required=True, help="longmemeval_s_cleaned.json (see download_longmemeval.py)")
    lme.add_argument("--limit", type=int, default=0)
    lme.add_argument("--out", help="write the full report as JSON")
    args = parser.parse_args()

    if args.command == "cases":
        from app.personal_graph.evaluate_cases import evaluate

        splits = ("dev", "holdout") if args.split == "all" else (args.split,)
        report = {split: evaluate(split, with_distractors=not args.no_distractors) for split in splits}
        for part in report.values():
            _print_cases(part)
    elif args.command == "longmemeval":
        import app.research  # noqa: F401
        from app.personal_graph.evaluate_longmemeval import evaluate

        report = evaluate(args.data, args.limit)
        _print_longmemeval(report)
    else:
        from app.personal_graph.evaluate_locomo import evaluate

        report = evaluate(args.data, args.embedding_model, args.limit_samples)
        _print_locomo(report)
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
