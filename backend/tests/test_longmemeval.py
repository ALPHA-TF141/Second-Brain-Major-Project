"""
LongMemEval adapter: corpus construction, scoring, parity with the app's own
ingestion, isolation from the live database, and the command line.

Needs only requirements-research: the embedder and vector store are faked
where a test needs dense retrieval.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import app.research  # noqa: F401  (registers ORM mappers)
from app.database.init_db import init_database
from app.database.session import SessionLocal
from app.embeddings.embedding_model import embedding_model
from app.models.memory import Memory, SearchIndex
from app.models.user import User
from app.research import longmemeval as lme
from app.services import memory_crud
from app.vectorstore.chroma_store import chroma_store
from app.workers import embedding_worker as embedding_worker_module

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def make_instance(question_id="q1", question_type="single-session-user"):
    return {
        "question_id": question_id,
        "question_type": question_type,
        "question": "What degree did I graduate with?",
        "answer": "Business Administration",
        "question_date": "2023/05/30 (Tue) 23:40",
        "haystack_session_ids": ["sharegpt_1", "answer_280352e9", "ultrachat_2"],
        "haystack_dates": ["2023/05/20 (Sat) 02:21", "2023/05/25 (Thu) 10:00", "2023/05/21 (Sun) 08:00"],
        "haystack_sessions": [
            [{"role": "user", "content": "Can you suggest a dinner recipe with lentils?"},
             {"role": "assistant", "content": "Try a lentil soup with cumin."}],
            [{"role": "user", "content": "I graduated with a degree in Business Administration. Career tips?",
              "has_answer": True},
             {"role": "assistant", "content": "Consider management consulting.", "has_answer": False},
             {"role": "user", "content": "What about networking events?", "has_answer": False}],
            [{"role": "user", "content": "How do I fix a leaking kitchen tap?"},
             {"role": "assistant", "content": "Replace the washer."}],
        ],
        "answer_session_ids": ["answer_280352e9"],
    }


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ protocol
def test_turn_units_use_official_ids():
    units = lme.build_units(make_instance(), "turn", "user")
    assert [u.corpus_id for u in units] == [
        "sharegpt_1_1", "answer_280352e9_1", "noans_280352e9_3", "ultrachat_2_1"]
    assert lme.correct_ids(units) == ["answer_280352e9_1"]
    everyone = lme.build_units(make_instance(), "turn", "all")
    assert "noans_280352e9_2" in [u.corpus_id for u in everyone]
    assert len(everyone) == 7


def test_session_units_join_user_turns():
    units = lme.build_units(make_instance(), "session", "user")
    assert [u.corpus_id for u in units] == ["sharegpt_1", "answer_280352e9", "ultrachat_2"]
    assert "management consulting" not in units[1].text
    assert units[1].text.startswith("I graduated") and units[1].text.endswith("networking events?")


def test_averages_skip_abstention_and_evidence_free_questions():
    assert lme.counts_for_retrieval(make_instance())
    assert not lme.counts_for_retrieval(make_instance("q2_abs"))
    assistant_only = make_instance()
    assistant_only["haystack_sessions"][1][0]["has_answer"] = False
    assistant_only["haystack_sessions"][1][1]["has_answer"] = True
    assert not lme.counts_for_retrieval(assistant_only)
    assert lme.counts_for_retrieval(assistant_only, roles="all")


def test_time_shift_places_the_question_now():
    now = datetime(2030, 1, 1, 12, 0)
    instance = make_instance()
    shift = lme.time_shift(instance, now)
    assert lme.parse_date(instance["question_date"]) + shift == now
    instance["haystack_dates"][0] = "2023/06/15 (Thu) 09:00"  # after the question date
    assert lme.parse_date("2023/06/15 (Thu) 09:00") + lme.time_shift(instance, now) == now


def test_scores_come_from_the_official_metric_code():
    units = lme.build_units(make_instance(), "turn", "user")
    # evidence (index 1) ranked third
    metrics = lme.score_ranking([0, 3, 1, 2], units, "turn", [1, 3])
    assert metrics["turn"]["recall_any@1"] == 0.0
    assert metrics["turn"]["recall_all@3"] == 1.0
    assert metrics["turn"]["ndcg_any@3"] == pytest.approx(1 / math.log2(3))
    assert metrics["session"]["recall_any@3"] == 1.0
    # a non-evidence turn of the evidence session does not count (upstream turn2session)
    assert lme.score_ranking([2], units, "turn", [1])["session"]["recall_any@1"] == 0.0


def test_config_names_are_validated():
    for name in ("app", "app-chat", "vanilla:tfidf", "adaptive_graph:neural"):
        lme.validate_config(name)
    for name in ("adaptive", "adaptive:faiss", "live"):
        with pytest.raises(ValueError):
            lme.validate_config(name)


# ------------------------------------------------------------------ parity with the app
def test_stored_fields_match_manual_memory_creation():
    content = "I graduated with a degree in Business Administration and then moved to Pune for work."
    with lme.EvaluationStore() as store, store.question() as db:
        user_id = db.query(User).first().id
        manual = memory_crud.create_memory(db, user_id, content)
        manual_fields = (manual.title, manual.content, manual.topic_label, manual.category,
                         manual.source_type, manual.app_source)
        manual_index = db.query(SearchIndex).filter(SearchIndex.memory_id == manual.id).one().searchable_text
    with lme.EvaluationStore() as store, store.question() as db:
        unit = lme.Unit("s_1", 0, 1, datetime(2023, 5, 20), f"  {content}  ")
        ingested = lme.ingest(db, [unit], timedelta(0))
        stored = db.query(Memory).filter(Memory.id == ingested.memory_ids[0]).one()
        assert (stored.title, stored.content, stored.topic_label, stored.category,
                stored.source_type, stored.app_source) == manual_fields
        index = db.query(SearchIndex).filter(SearchIndex.memory_id == stored.id).one()
        assert index.searchable_text == manual_index


def test_vectors_match_the_embedding_worker(monkeypatch):
    encoded, upserts = [], []
    monkeypatch.setattr(embedding_model, "encode",
                        lambda texts: encoded.extend(texts) or [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(chroma_store, "upsert", lambda **payload: upserts.append(payload))
    with lme.EvaluationStore() as store, store.question() as db:
        ingested = lme.ingest(db, lme.build_units(make_instance())[:1], timedelta(0))
        lme.index_vectors(db, ingested.memory_ids)
        ours_text, ours = encoded[:], upserts[:]
        monkeypatch.setattr(embedding_worker_module, "SessionLocal", lambda: db)
        embedding_worker_module.embedding_worker._index_memory(ingested.memory_ids[0])
    assert encoded[len(ours_text):] == ours_text
    theirs = upserts[len(ours)]
    for key in ("ids", "documents", "metadatas"):
        assert theirs[key] == ours[0][key]


# ------------------------------------------------------------------ evaluation
def test_evaluate_instance_is_isolated_from_the_live_database():
    init_database()  # the "live" database the adapter must not touch
    live = SessionLocal()
    before = live.query(Memory).count()
    saved_dir = chroma_store.persist_dir
    configs = ["app-keyword", "vanilla:bm25", "hybrid:tfidf", "graph:tfidf", "adaptive:tfidf",
               "adaptive_graph:bm25"]
    with lme.EvaluationStore() as store:
        record = lme.evaluate_instance(store, make_instance(), configs)
        root = store.root
    assert live.query(Memory).count() == before
    live.close()
    assert chroma_store.persist_dir == saved_dir
    assert not root.exists()
    assert record["counted"] and record["n_units"] == 4 and record["n_correct"] == 1
    for name in configs:
        assert record["configs"][name]["metrics"]["session"]["recall_any@5"] == 1.0, name
        assert record["configs"][name]["ranked"], name


def test_a_neural_config_never_silently_falls_back():
    with lme.EvaluationStore() as store, store.question() as db:
        lme.ingest(db, lme.build_units(make_instance()), timedelta(0))
        with lme.embeddings_disabled(), pytest.raises(RuntimeError, match="fell back"):
            lme.retrieve(db, "degree", "vanilla:neural")


@pytest.fixture()
def fake_dense(monkeypatch):
    """A deterministic stand-in for the embedder and Chroma."""
    stored = []
    monkeypatch.setattr(embedding_model, "encode", lambda texts: [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(chroma_store, "upsert", lambda **p: stored.extend(zip(p["ids"], p["documents"])))

    def query(_vector, n_results=8, where=None):
        ranked = sorted(stored, key=lambda item: "degree" not in item[1])[:n_results]
        return {"ids": [[i for i, _ in ranked]], "distances": [[0.4 + 0.1 * n for n in range(len(ranked))]]}

    monkeypatch.setattr(chroma_store, "query", query)


def test_reader_prompts(fake_dense):
    with lme.EvaluationStore() as store:
        chat = lme.hypothesis_messages(store, make_instance(), reader="app", roles="all",
                                       granularity="turn", top_sessions=2, max_chars=10_000)
    system, user = chat
    assert "JARVIS" in system["content"]
    assert "Business Administration" in user["content"]
    assert "Time: 2023-05-25 10:00:00\n" in user["content"]  # original date, not the shifted one

    with lme.EvaluationStore() as store:
        upstream = lme.hypothesis_messages(store, make_instance(), reader="longmemeval", roles="user",
                                           granularity="turn", top_sessions=2, max_chars=10_000)
    prompt = upstream[0]["content"]
    assert "Current Date: 2023/05/30 (Tue) 23:40" in prompt
    assert "assistant: Consider management consulting." in prompt  # full sessions, both roles
    dates = [line for line in prompt.splitlines() if line.startswith("Session Date:")]
    assert dates == sorted(dates) and len(dates) == 2


def test_generation_never_uses_the_offline_fallback(monkeypatch):
    from app.llm.llm_client import llm_client

    async def silent(_messages):
        return
        yield

    monkeypatch.setattr(llm_client, "is_ollama", lambda: False)
    monkeypatch.setattr(llm_client, "_stream_openai", silent)
    with pytest.raises(RuntimeError, match="empty answer"):
        asyncio.run(lme.generate_answer([{"role": "user", "content": "hi"}], reader="app", num_ctx=2048))


# ------------------------------------------------------------------ command line
def test_command_line_summary_and_resume(tmp_path, capsys):
    runner = load_script("run_longmemeval")
    data = tmp_path / "data.json"
    data.write_text(json.dumps([make_instance(), make_instance("q2_abs")]))
    out, summary_path = tmp_path / "run", tmp_path / "summary.json"
    arguments = ["retrieval", "--data", str(data), "--configs", "app-keyword,hybrid:tfidf",
                 "--out-dir", str(out), "--summary", str(summary_path)]
    runner.main(arguments)
    summary = json.loads(summary_path.read_text())
    assert summary["results"]["instances"] == 2 and summary["results"]["counted"] == 1
    assert summary["results"]["configs"]["app-keyword"]["overall"]["session"]["recall_any@1"] == 1.0
    assert summary["dataset"]["sha256"] == hashlib.sha256(data.read_bytes()).hexdigest()

    runner.main(arguments)
    assert "2 already done" in capsys.readouterr().out
    assert len((out / "records.jsonl").read_text().splitlines()) == 2
    with pytest.raises(SystemExit):
        runner.main(arguments + ["--granularity", "session"])


def test_sampling_is_stratified_and_reproducible():
    runner = load_script("run_longmemeval")
    instances = [make_instance(f"q{i}", ["multi-session", "temporal-reasoning"][i % 2]) for i in range(10)]
    args = runner.parser().parse_args(["retrieval", "--sample", "4"])
    picked = runner.select(instances, args)
    assert picked == runner.select(instances, args)
    types = [x["question_type"] for x in picked]
    assert types.count("multi-session") == types.count("temporal-reasoning") == 2


def test_download_verifies_the_checksum(tmp_path, monkeypatch):
    downloader = load_script("download_longmemeval")
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    content = b'[{"question_id": "x"}]'
    monkeypatch.setitem(downloader.FILES, "oracle",
                        ("longmemeval_oracle.json", hashlib.sha256(content).hexdigest()))
    (mirror / "longmemeval_oracle.json").write_bytes(content)
    path = downloader.download("oracle", tmp_path / "data", base_url=mirror.as_uri())
    assert path.read_bytes() == content

    (mirror / "longmemeval_oracle.json").write_bytes(b"tampered")
    with pytest.raises(SystemExit, match="checksum mismatch"):
        downloader.download("oracle", tmp_path / "other", base_url=mirror.as_uri())
    assert not list((tmp_path / "other").iterdir())


def test_vendored_judge_prompts_are_importable():
    for package in ("openai", "backoff", "tqdm"):
        pytest.importorskip(package)
    from third_party.longmemeval.evaluate_qa import get_anscheck_prompt

    prompt = get_anscheck_prompt("temporal-reasoning", "How many days?", "3", "4 days")
    assert "off-by-one" in prompt
