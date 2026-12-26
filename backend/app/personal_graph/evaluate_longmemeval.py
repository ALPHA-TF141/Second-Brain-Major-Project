"""
LongMemEval retrieval with and without the personal graph.

Official turn-level setup: the corpus is the user's turns, scored with the
vendored LongMemEval metrics. The flat system is BM25; the graph systems put
up to three sources behind their facts ahead of the same BM25 ranking. No LLM,
so nothing here measures answer accuracy.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict

from app.personal_graph.consolidate import POLICIES, consolidate
from app.personal_graph.extract import extract
from app.personal_graph.query import BM25, answer, fuse
from app.research.longmemeval import (build_units, counts_for_retrieval, load_instances,
                                      parse_date, score_ranking)

SYSTEMS = ("flat", "temporal_graph", "consolidation_only", "conflict_only", "full")
KS = (5, 10)
DEPTH = 50
REPORTED = ("recall_any@5", "recall_all@5", "recall_any@10", "recall_all@10", "ndcg_any@10")


def evaluate(path: str, limit: int = 0, progress=print) -> dict:
    instances = load_instances(path)
    if limit:
        instances = instances[:limit]
    values = defaultdict(list)          # (system, level, metric, type) -> values
    totals = Counter()
    counted = 0
    for number, instance in enumerate(instances, start=1):
        if not counts_for_retrieval(instance, "user"):
            continue
        counted += 1
        units = build_units(instance, "turn", "user")
        as_of = parse_date(instance["question_date"])
        started = time.perf_counter()
        claims = []
        for index, unit in enumerate(units):
            claims.extend(extract(unit.text, recorded_at=unit.date, source_id=index))
        totals["extract_seconds"] += time.perf_counter() - started
        totals["turns"] += len(units)
        totals["claims"] += len(claims)

        ranked = BM25([u.text for u in units]).search(instance["question"], DEPTH)
        for system in SYSTEMS:
            ids = ranked
            if system != "flat":
                started = time.perf_counter()
                facts = consolidate(claims, POLICIES[system], as_of)
                result = answer(instance["question"], claims, policy=POLICIES[system], as_of=as_of,
                                names=[], facts=facts)
                totals[f"seconds_{system}"] += time.perf_counter() - started
                ids = fuse(result.evidence_ids(), ranked, DEPTH)
                totals[f"used_{system}"] += int(ids[:5] != ranked[:5])
            metrics = score_ranking(ids, units, "turn", KS)
            for level, scores in metrics.items():
                for metric, value in scores.items():
                    values[(system, level, metric, instance["question_type"])].append(value)
                    values[(system, level, metric, "overall")].append(value)
        if number % 100 == 0:
            progress(f"{number}/{len(instances)}")

    mean = lambda v: round(sum(v) / len(v), 4) if v else None
    types = sorted({t for *_, t in values} - {"overall"})
    report = {"dataset": "LongMemEval", "questions": len(instances), "counted": counted,
              "corpus": "user turns", "ranker": "bm25", "graph_slots": 3, "systems": {}}
    for system in SYSTEMS:
        report["systems"][system] = {
            level: {t: {m: mean(values[(system, level, m, t)]) for m in REPORTED}
                    for t in ["overall"] + types}
            for level in ("turn", "session")}
    report["cost"] = {
        "turns": totals["turns"], "claims": totals["claims"],
        "extract_ms_per_turn": round(1000 * totals["extract_seconds"] / max(1, totals["turns"]), 3),
        "consolidate_and_query_ms_per_question": {
            s: round(1000 * totals[f"seconds_{s}"] / max(1, counted), 1) for s in SYSTEMS[1:]},
        "questions_where_graph_changed_top5": {s: totals[f"used_{s}"] for s in SYSTEMS[1:]},
    }
    return report
