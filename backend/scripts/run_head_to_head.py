#!/usr/bin/env python
"""
Head-to-head on the controlled personal-memory cases, with paired statistics.

    python backend/scripts/run_head_to_head.py [--out backend/personal_graph_head_to_head_results.json]

Systems compared on the same questions, the same extractor and the same
distractor notes:

  flat               similarity ranking only (no graph)
  latest_wins        deterministic newest-wins supersession per slot: no
                     volatility horizons, no hedging, no conflict states.
                     Stand-in for rule-based supersession systems.
  consolidation_only the project's policy without the conflict model
  full               the project's policy (consolidation + conflicts)

For each pair of systems we report the accuracy difference on the same
questions, an exact two-sided McNemar test on the discordant questions, and a
95% paired bootstrap interval. No LLM is used anywhere.

Caveat: the cases were written by the same author as the code. This measures
which policy behaves as designed on these cases, not accuracy on real users.
"""
import argparse
import json
import random
import sys
from collections import defaultdict
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import _bench_env  # noqa: E402,F401

from app.personal_graph.evaluate_cases import CASES_DIR, load_cases, run_case  # noqa: E402

SYSTEMS = ("flat", "latest_wins", "consolidation_only", "full")
PAIRS = (("full", "latest_wins"), ("full", "consolidation_only"), ("full", "flat"),
         ("latest_wins", "flat"))
BOOTSTRAP = 10_000
SEED = 0


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from discordant counts b and c."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def paired(rows_a: list, rows_b: list) -> dict:
    a = [int(r["correct"]) for r in rows_a]
    b = [int(r["correct"]) for r in rows_b]
    n = len(a)
    only_a = sum(1 for x, y in zip(a, b) if x and not y)
    only_b = sum(1 for x, y in zip(a, b) if y and not x)
    rng = random.Random(SEED)
    diffs = []
    for _ in range(BOOTSTRAP):
        idx = [rng.randrange(n) for _ in range(n)]
        diffs.append(sum(a[i] - b[i] for i in idx) / n)
    diffs.sort()
    return {
        "questions": n,
        "accuracy_a": round(sum(a) / n, 4),
        "accuracy_b": round(sum(b) / n, 4),
        "difference": round((sum(a) - sum(b)) / n, 4),
        "ci95": [round(diffs[int(0.025 * BOOTSTRAP)], 4), round(diffs[int(0.975 * BOOTSTRAP)], 4)],
        "a_only_correct": only_a,
        "b_only_correct": only_b,
        "mcnemar_p": round(mcnemar_exact(only_a, only_b), 6),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(HERE.parent / "personal_graph_head_to_head_results.json"))
    args = parser.parse_args()

    distractors = json.loads((CASES_DIR / "distractors.json").read_text())["episodes"]
    report = {"systems": list(SYSTEMS), "bootstrap": BOOTSTRAP, "seed": SEED, "splits": {}}
    pooled = defaultdict(list)
    for split in ("dev", "holdout"):
        cases = load_cases(split)
        rows = {s: [] for s in SYSTEMS}
        for case in cases:
            for s in SYSTEMS:
                rows[s].extend(run_case(case, distractors, s))
        for s in SYSTEMS:
            pooled[s].extend(rows[s])
        report["splits"][split] = _summarise(rows, len(cases))
        print(f"\n{split}: {len(cases)} cases, {len(rows[SYSTEMS[0]])} questions")
        for s in SYSTEMS:
            print(f"  {s:20s} accuracy {sum(r['correct'] for r in rows[s]) / len(rows[s]):.4f}")

    report["pooled"] = _summarise(pooled, len(load_cases("dev")) + len(load_cases("holdout")))
    print("\npooled, paired comparisons:")
    for a, b in PAIRS:
        p = report["pooled"]["pairs"][f"{a} vs {b}"]
        print(f"  {a} vs {b}: diff {p['difference']:+.4f}  95% CI {p['ci95']}  "
              f"discordant {p['a_only_correct']}/{p['b_only_correct']}  McNemar p={p['mcnemar_p']}")

    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"\nwrote {args.out}")
    return 0


def _summarise(rows: dict, cases: int) -> dict:
    out = {"cases": cases, "accuracy": {}, "stale_answer_rate": {}, "by_category": {}, "pairs": {}}
    for s, rs in rows.items():
        out["accuracy"][s] = round(sum(r["correct"] for r in rs) / len(rs), 4)
        judged = [r for r in rs if r["outcome"] != "abstain"]
        out["stale_answer_rate"][s] = round(sum(r["stale"] for r in judged) / len(judged), 4) if judged else None
        cats = defaultdict(list)
        for r in rs:
            cats[r["category"]].append(r["correct"])
        out["by_category"][s] = {c: round(sum(v) / len(v), 4) for c, v in sorted(cats.items())}
    for a, b in PAIRS:
        out["pairs"][f"{a} vs {b}"] = paired(rows[a], rows[b])
    return out


if __name__ == "__main__":
    raise SystemExit(main())
