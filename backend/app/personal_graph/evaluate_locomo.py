"""
LoCoMo (https://github.com/snap-research/LoCoMo, CC BY-NC 4.0) evaluation.

No LLM is used. Measured:
  * evidence retrieval: share of gold evidence turns in the top k, per category
  * temporal questions (category 2): the date answered, scored with LoCoMo's
    normalisation and Porter-stemmed token F1
  * memory size, update cost and retrieval latency
Not measured: answer quality for the other categories, which needs an LLM.

The dataset is read from a local clone and is not copied into this repository.
"""
from __future__ import annotations

import json
import re
import string
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from app.personal_graph.consolidate import POLICIES, consolidate
from app.personal_graph.extract import extract
from app.personal_graph.query import BM25, answer, analyze, fuse
from app.personal_graph.timeparse import find_times, format_date, format_time

CATEGORIES = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop", 5: "adversarial"}
KS = (5, 10, 25)
SYSTEMS = ("flat", "temporal_graph", "consolidation_only", "conflict_only", "full")


def _ids(text: str) -> list:
    return [f"D{int(a)}:{int(b)}" for a, b in re.findall(r"D:?(\d+):(\d+)", text)]


def load(path: str) -> list:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def turns(sample: dict) -> list:
    """(dia_id, said_at, speaker, text) in order."""
    conversation = sample["conversation"]
    numbers = sorted(int(m.group(1)) for key in conversation
                     for m in [re.fullmatch(r"session_(\d+)", key)] if m)
    out = []
    for number in numbers:
        started = datetime.strptime(conversation[f"session_{number}_date_time"], "%I:%M %p on %d %B, %Y")
        for index, turn in enumerate(conversation[f"session_{number}"]):
            text = turn.get("text", "")
            if turn.get("blip_caption"):
                text += f" [shares an image: {turn['blip_caption']}]"
            out.append((_ids(turn["dia_id"])[0], started + timedelta(seconds=index), turn["speaker"], text,
                        turn.get("text", "")))
    return out


# ---------------------------------------------------------------- official-style scoring
def _normalize(text: str) -> str:
    text = text.replace(",", "").lower()
    text = "".join(c for c in text if c not in set(string.punctuation))
    return " ".join(re.sub(r"\b(a|an|the|and)\b", " ", text).split())


def token_f1(prediction: str, truth: str, stem) -> float:
    pred = [stem(w) for w in _normalize(prediction).split()]
    gold = [stem(w) for w in _normalize(truth).split()]
    same = sum((Counter(pred) & Counter(gold)).values())
    if not same:
        return 0.0
    precision, recall = same / len(pred), same / len(gold)
    return 2 * precision * recall / (precision + recall)


def resolved_date(said_at: datetime, text: str) -> str:
    """The first time expression in a turn, resolved against its session date."""
    refs = [r for r in find_times(text, said_at) if r.kind == "point"]
    if not refs:
        return format_date(said_at)
    return format_time(refs[0].start, refs[0].precision, said_at)


class DenseRanker:
    def __init__(self, model, texts: list):
        self.model = model
        self.vectors = model.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
        self.cache: dict = {}

    def prepare(self, queries: list) -> None:
        vectors = self.model.encode(queries, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
        self.cache = dict(zip(queries, vectors))

    def search(self, query: str, k: int) -> list:
        import numpy as np

        scores = self.vectors @ self.cache[query]
        return list(np.argsort(-scores)[:k])


def evaluate(path: str, embedding_model: str = "", limit_samples: int = 0, progress=print) -> dict:
    from nltk.stem import PorterStemmer

    stem = PorterStemmer().stem
    model = None
    if embedding_model:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(embedding_model)
    data = load(path)
    if limit_samples:
        data = data[:limit_samples]

    rankers = ["bm25"] + (["dense"] if model else [])
    recall = defaultdict(list)          # (ranker, system, k, category) -> values
    dates = defaultdict(list)           # (ranker, method) -> F1 values
    latency = defaultdict(float)
    totals = Counter()
    status_counts = defaultdict(Counter)

    for sample in data:
        episodes = turns(sample)
        names = [sample["conversation"]["speaker_a"], sample["conversation"]["speaker_b"]]
        index_of = {dia: i for i, (dia, *_) in enumerate(episodes)}
        started = time.perf_counter()
        claims = []
        for i, (_, said_at, speaker, _, spoken) in enumerate(episodes):
            # Only what the person said: image captions are not their statements.
            claims.extend(extract(spoken, recorded_at=said_at, speaker=speaker, names=names, source_id=i))
        totals["extract_seconds"] += time.perf_counter() - started
        as_of = episodes[-1][1] + timedelta(days=1)

        facts = {}
        for system in SYSTEMS[1:]:
            started = time.perf_counter()
            facts[system] = consolidate(claims, POLICIES[system], as_of)
            totals[f"consolidate_seconds_{system}"] += time.perf_counter() - started
            status_counts[system].update(f.status for f in facts[system] if f.relation != "event")

        totals.update(turns=len(episodes), claims=len(claims), questions=len(sample["qa"]),
                      raw_chars=sum(len(e[3]) for e in episodes),
                      claim_chars=sum(len(c.value) for c in claims))
        totals["event_claims"] += sum(c.relation == "event" for c in claims)

        documents = [f"{speaker}: {text}" for _, _, speaker, text, _ in episodes]
        searchers = {"bm25": BM25(documents)}
        if model:
            searchers["dense"] = DenseRanker(model, documents)
            searchers["dense"].prepare([q["question"] for q in sample["qa"]])

        for qa in sample["qa"]:
            question, category = qa["question"], qa["category"]
            gold = [index_of.get(i) for e in qa.get("evidence", []) for i in _ids(e)]
            totals["gold_ids_missing_from_conversation"] += sum(g is None for g in gold)
            graph = {}
            for system in SYSTEMS[1:]:
                started = time.perf_counter()
                graph[system] = answer(question, claims, policy=POLICIES[system], as_of=as_of,
                                       names=names, facts=facts[system])
                latency[system] += time.perf_counter() - started
            for ranker in rankers:
                started = time.perf_counter()
                ranked = [int(i) for i in searchers[ranker].search(question, max(KS))]
                latency[ranker] += time.perf_counter() - started
                for system in SYSTEMS:
                    ids = ranked if system == "flat" else None
                    for k in KS:
                        top = ranked[:k] if system == "flat" else fuse(graph[system].evidence_ids(), ranked, k)
                        if gold:
                            recall[(ranker, system, k, category)].append(sum(g in top for g in gold) / len(gold))
                if category == 2:
                    best = episodes[ranked[0]] if ranked else episodes[-1]
                    truth = str(qa["answer"])
                    fallback = resolved_date(best[1], best[4])
                    timed = analyze(question, as_of, names).wants_time
                    result = graph["full"]
                    from_graph = timed and result.outcome == "answer" and bool(result.values)
                    for method, predicted in (("session_date_of_top_turn", format_date(best[1])),
                                              ("resolved_date_of_top_turn", fallback),
                                              ("graph_event_date_else_resolved", result.values[0] if from_graph else fallback)):
                        dates[(ranker, method)].append(token_f1(predicted, truth, stem))
                    totals[f"temporal_from_graph_{ranker}"] += int(from_graph)
        progress(f"{sample['sample_id']}: {len(episodes)} turns, {len(claims)} claims")

    mean = lambda values: round(sum(values) / len(values), 4) if values else None
    report = {"dataset": "LoCoMo locomo10", "samples": len(data),
              "embedding_model": Path(embedding_model).name if model else None,
              "graph_slots": 3, "recall": {}, "temporal_f1": {}, "cost": {}}
    for ranker in rankers:
        report["recall"][ranker] = {}
        for system in SYSTEMS:
            rows = {}
            for k in KS:
                by_category = {CATEGORIES[c]: mean(recall[(ranker, system, k, c)]) for c in CATEGORIES}
                answerable = [v for c in (1, 2, 3, 4) for v in recall[(ranker, system, k, c)]]
                rows[f"recall@{k}"] = {"categories_1_to_4": mean(answerable), **by_category}
            report["recall"][ranker][system] = rows
        report["temporal_f1"][ranker] = {
            method: mean(values) for (r, method), values in dates.items() if r == ranker}
        report["temporal_f1"][ranker]["questions"] = len(dates[(ranker, "session_date_of_top_turn")])
        report["temporal_f1"][ranker]["answered_from_graph"] = totals[f"temporal_from_graph_{ranker}"]
    report["cost"] = {
        "turns": totals["turns"], "questions": totals["questions"],
        "claims": totals["claims"], "event_claims": totals["event_claims"],
        "raw_chars": totals["raw_chars"], "claim_value_chars": totals["claim_chars"],
        "extract_ms_per_turn": round(1000 * totals["extract_seconds"] / totals["turns"], 3),
        "consolidate_ms_per_conversation": {s: round(1000 * totals[f"consolidate_seconds_{s}"] / len(data), 1)
                                            for s in SYSTEMS[1:]},
        "query_ms": {name: round(1000 * seconds / totals["questions"], 2) for name, seconds in latency.items()},
        "attribute_fact_status": {s: dict(c) for s, c in status_counts.items()},
        "gold_ids_missing_from_conversation": totals["gold_ids_missing_from_conversation"],
    }
    return report
