"""
Controlled user-memory cases, run through flat retrieval and four graph systems.

Deterministic and model-free: the same rule extractor feeds every system, so
differences come from retrieval, temporal representation, consolidation and
conflict handling. Answers are read from evidence without an LLM.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from app.personal_graph.claims import SELF
from app.personal_graph.consolidate import POLICIES, consolidate
from app.personal_graph.extract import extract
from app.personal_graph.query import BM25, answer, flat_answer, fuse, terms

CASES_DIR = Path(__file__).resolve().parent.parent / "research" / "memory_cases"
SYSTEMS = ("flat", "temporal_graph", "consolidation_only", "conflict_only", "full")
TOP_K = 5


def load_cases(split: str) -> list:
    return json.loads((CASES_DIR / f"{split}.json").read_text(encoding="utf-8"))["cases"]


def _episodes(case: dict, distractors: list) -> list:
    """(recorded_at, speaker, text) in the order they were said."""
    own = [(datetime.fromisoformat(d) + timedelta(hours=12, minutes=i), who, text, i)
           for i, (d, who, text) in enumerate(case["episodes"])]
    noise = [(datetime.fromisoformat(d) + timedelta(hours=9), who, text, None) for d, who, text in distractors]
    return sorted(own + noise, key=lambda e: e[0])


def _contains(value: str, expected: str) -> bool:
    a, b = " ".join(terms(value)) or value.lower(), " ".join(terms(expected)) or expected.lower()
    return f" {b} " in f" {a} " or value.strip().lower() == expected.strip().lower()


def _score(result, spec: dict, gold_ids: set, texts: dict) -> dict:
    expected, values = spec["expect"], result.values
    right_values = all(any(_contains(v, e) for v in values) for e in spec["values"])
    stale = any(_contains(v, s) for v in values for s in spec["stale"])
    extra = [v for v in values if spec["values"] and not any(_contains(v, e) for e in spec["values"])]
    correct = result.outcome == expected and (expected == "abstain" or (right_values and not extra and not stale))
    cited = list(dict.fromkeys(s for f in result.facts for s in f.sources))
    # A cited source is faithful when the stated value is derivable from it:
    # the text mentions it, or the value is a date resolved from that source.
    faithful = [s for s in cited if any(
        v.lower() in texts[s].lower() or set(terms(v)) & set(terms(texts[s]))
        or any(ch.isdigit() for ch in v) for v in values)]
    return {
        "correct": correct,
        "outcome": result.outcome,
        "stale": stale and result.outcome != "conflict",
        "evidence_recall": (len(gold_ids & set(result.retrieved)) / len(gold_ids)) if gold_ids else None,
        "evidence_precision": (len(gold_ids & set(cited)) / len(cited)) if cited and gold_ids else None,
        "faithfulness": (len(faithful) / len(cited)) if cited else None,
        "values": values,
    }


def run_case(case: dict, distractors: list, system: str) -> list:
    episodes = _episodes(case, distractors)
    names = sorted({who for _, who, _, _ in episodes} - {SELF})
    by_id = {index: (at, who, text) for index, (at, who, text, _) in enumerate(episodes)}
    gold_index = {own: index for index, (*_, own) in enumerate(episodes) if own is not None}
    started = time.perf_counter()
    claims = []
    for index, (at, who, text, _) in enumerate(episodes):
        claims.extend(extract(text, recorded_at=at, speaker=who, names=names, source_id=index))
    ingest = time.perf_counter() - started

    rows = []
    for spec in case["questions"]:
        as_of = datetime.fromisoformat(spec["date"]) + timedelta(hours=18)
        known = [i for i, (at, *_) in enumerate(by_id.values()) if at <= as_of]
        ranker = BM25([f"{by_id[i][1]}: {by_id[i][2]}" for i in known])
        started = time.perf_counter()
        ranked = [known[i] for i in ranker.search(spec["question"], TOP_K)]
        if system == "flat":
            result = flat_answer(spec["question"], ranked, claims, by_id, as_of=as_of, names=names)
            retrieved = ranked
        else:
            policy = POLICIES[system]
            facts = consolidate(claims, policy, as_of)
            result = answer(spec["question"], claims, policy=policy, as_of=as_of, names=names, facts=facts)
            retrieved = fuse(result.evidence_ids(), ranked, TOP_K)
        latency = time.perf_counter() - started
        result.retrieved = retrieved
        row = _score(result, spec, {gold_index[i] for i in spec["evidence"]}, {i: by_id[i][2] for i in by_id})
        row.update(case=case["id"], category=case["category"], question=spec["question"],
                   expected=spec["expect"], latency_ms=latency * 1000,
                   ingest_ms_per_episode=ingest * 1000 / len(episodes))
        rows.append(row)
    return rows


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def _detection(rows: list, label: str) -> dict:
    predicted = [r for r in rows if r["outcome"] == label]
    actual = [r for r in rows if r["expected"] == label]
    hit = sum(1 for r in actual if r["outcome"] == label)
    return {"precision": round(hit / len(predicted), 4) if predicted else None,
            "recall": round(hit / len(actual), 4) if actual else None,
            "predicted": len(predicted), "actual": len(actual)}


def evaluate(split: str, systems=SYSTEMS, with_distractors: bool = True) -> dict:
    cases = load_cases(split)
    distractors = json.loads((CASES_DIR / "distractors.json").read_text())["episodes"] if with_distractors else []
    report = {"split": split, "cases": len(cases), "top_k": TOP_K,
              "distractors": len(distractors), "systems": {}}
    for system in systems:
        rows = [row for case in cases for row in run_case(case, distractors, system)]
        categories = defaultdict(list)
        for row in rows:
            categories[row["category"]].append(row)
        report["systems"][system] = {
            "questions": len(rows),
            "accuracy": _mean(float(r["correct"]) for r in rows),
            "accuracy_by_category": {c: _mean(float(r["correct"]) for r in v) for c, v in sorted(categories.items())},
            "stale_answer_rate": _mean(float(r["stale"]) for r in rows if r["outcome"] != "abstain"),
            "conflict": _detection(rows, "conflict"),
            "abstention": _detection(rows, "abstain"),
            "evidence_recall": _mean(r["evidence_recall"] for r in rows),
            "evidence_precision": _mean(r["evidence_precision"] for r in rows),
            "provenance_faithfulness": _mean(r["faithfulness"] for r in rows),
            "latency_ms": _mean(r["latency_ms"] for r in rows),
            "ingest_ms_per_episode": _mean(r["ingest_ms_per_episode"] for r in rows),
            "errors": [{k: r[k] for k in ("case", "question", "expected", "outcome", "values")}
                       for r in rows if not r["correct"]],
        }
    return report
