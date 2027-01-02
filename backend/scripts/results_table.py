#!/usr/bin/env python
"""
Build the results tables in the README from the JSON artefacts in backend/.

    python backend/scripts/results_table.py            # print markdown
    python backend/scripts/results_table.py --readme   # replace the block in README.md

Nothing is typed in by hand: every number is read from the artefact it names.
Run the benchmark scripts first (see README, "Research layer and benchmark").
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
README = ROOT / "README.md"
START = "<!-- RESULTS:START -->"
END = "<!-- RESULTS:END -->"


def _load(name: str) -> dict:
    return json.loads((BACKEND / name).read_text(encoding="utf-8"))


def _f(value, digits=3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def core_table() -> str:
    data = _load("benchmark_results.json")["results"]
    rows = ["| Pipeline | Hit@5 | MRR | Stale@1 | Leak | Duplicate |", "|---|---|---|---|---|---|"]
    names = {"vanilla": "Vanilla dense", "hybrid": "Hybrid", "graph": "Graph-augmented", "adaptive": "Adaptive (proposed)"}
    for key, label in names.items():
        r = data[key]
        rows.append(f"| {label} | {_f(r['hit_at_k'])} | {_f(r['mrr'], 4)} | {_f(r['stale_top1_rate'])} | "
                    f"{_f(r['forgotten_leak_rate'])} | {_f(r['duplicate_rate'])} |")
    return "\n".join(rows)


def multi_user_table() -> str:
    data = _load("benchmark_multi_user_results.json")
    stats = _load("stats_results.json")["personas"]["cluster_bootstrap"]
    sig = data["significance"]
    summary = data["summary"]
    rows = ["| Pipeline | Hit@5 | MRR | Stale@1 | Leak | Wilcoxon p (stale, vs adaptive) |", "|---|---|---|---|---|---|"]
    names = {"vanilla": "Vanilla dense", "hybrid": "Hybrid", "graph": "Graph-augmented", "adaptive": "Adaptive (proposed)"}
    for key, label in names.items():
        s = summary[key]
        p = _f(sig[key]["stale_p_value"], 4) if key in sig else "baseline"
        rows.append(f"| {label} | {_f(s['hit_at_5'])} | {_f(s['mrr'], 3)} | {_f(s['stale_top1_rate'], 3)} | "
                    f"{_f(s['leak_rate'], 3)} | {p} |")
    rows.append("")
    rows.append("Persona-level 95% cluster bootstrap for the adaptive pipeline minus the baseline "
                "(30 queries from 5 personas; the queries are not independent):")
    rows.append("")
    rows.append("| Comparison | Δ MRR [95% CI] | Δ Stale@1 [95% CI] |")
    rows.append("|---|---|---|")
    for key, label in (("adaptive_vs_vanilla", "vs vanilla"), ("adaptive_vs_hybrid", "vs hybrid")):
        c = stats[key]
        rows.append(f"| {label} | {_f(c['delta_mrr'], 3)} {c['ci95']} | {_f(c['delta_stale_at_1'], 3)} {c['stale_ci95']} |")
    return "\n".join(rows)


def ablation_table() -> str:
    rows_in = _load("ablation_results.json")["rows"]
    rows = ["| Configuration (cumulative) | MRR | Stale@1 | Staleness | Duplicate | Leak |", "|---|---|---|---|---|---|"]
    for r in rows_in:
        rows.append(f"| {r['config']} | {_f(r['mrr'], 4)} | {_f(r['stale_top1_rate'])} | {_f(r['staleness_rate'])} | "
                    f"{_f(r['duplicate_rate'])} | {_f(r['forgotten_leak_rate'])} |")
    return "\n".join(rows)


def build() -> str:
    return "\n".join([
        "### Core benchmark (PersonalBrain-Bench v1, 11 queries, 9 answerable, k = 5)",
        "",
        "Command: `python backend/scripts/run_bench.py`  ·  artefact: `backend/benchmark_results.json`",
        "",
        core_table(),
        "",
        "### Multi-user benchmark (PersonalBrain-Bench v2, 5 personas, 30 queries)",
        "",
        "Command: `python backend/scripts/run_multi_user_bench.py` and `python backend/scripts/run_stats.py`  ·  "
        "artefacts: `backend/benchmark_multi_user_results.json`, `backend/stats_results.json`",
        "",
        multi_user_table(),
        "",
        "### Cumulative ablation (hybrid with one mechanism added per row)",
        "",
        "Command: `python backend/scripts/run_ablation.py`  ·  artefact: `backend/ablation_results.json`",
        "",
        ablation_table(),
        "",
        "Latency is machine-dependent and omitted. Personal-memory cases, LoCoMo and LongMemEval "
        "are in [docs/PERSONAL_GRAPH.md](docs/PERSONAL_GRAPH.md). Answer accuracy was not measured: "
        "no language model was run.",
    ])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--readme", action="store_true", help="replace the block between the markers in README.md")
    args = parser.parse_args()
    block = build()
    if not args.readme:
        print(block)
        return 0
    text = README.read_text(encoding="utf-8")
    if text.count(START) != 1 or text.count(END) != 1:
        raise SystemExit("README.md must contain exactly one RESULTS:START and one RESULTS:END marker")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    README.write_text(f"{head}{START}\n{block}\n{END}{tail}", encoding="utf-8")
    print(f"updated {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
