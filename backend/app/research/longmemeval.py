"""
LongMemEval adapter for Second Brain
====================================

LongMemEval (Wu et al., ICLR 2025, https://arxiv.org/abs/2410.10813) asks one
question after a long, multi-session chat history. Every instance brings its
own history, so each one is ingested into a throwaway SQLite database and a
throwaway Chroma directory, queried, and discarded. The user's database and
vector store are never opened.

Retrieval is scored with LongMemEval's metric code (``third_party/longmemeval``)
following its protocol: by default only user turns are indexed, evidence is
identified by the official corpus ids, and instances with no user-side evidence
(which includes the abstention questions) are left out of the averages.

Retriever configurations:

  app           the live search path, ``SemanticSearchEngine.hybrid_search``
  app-chat      what the chat sends to the language model
                (``RAGPipeline.retrieve``, top ``RAG_CONTEXT_LIMIT``)
  app-keyword   the live path without an embedding model (default install)
  app-cosine    what-if, not shipped: the live path on a cosine-space index
  MODE:DENSE    the research retriever; MODE is vanilla, hybrid, graph,
                adaptive or adaptive_graph; DENSE is neural, tfidf or bm25

See docs/LONGMEMEVAL.md.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.database.init_db import Base
from app.embeddings.embedding_model import embedding_model
from app.models.capture import MemorySession
from app.models.memory import Memory, SearchIndex
from app.models.user import User
from app.rag.pipeline import rag_pipeline
from app.research.pipeline import MODES, adaptive_retrieval
from app.semantic_search.search_engine import semantic_search_engine
from app.services.memory_crud import MAX_CONTENT_CHARS
from app.vectorstore.chroma_store import chroma_store
from third_party.longmemeval import eval_utils

DATE_FORMAT = "%Y/%m/%d (%a) %H:%M"  # e.g. "2023/05/20 (Sat) 02:21"
KS = (1, 3, 5, 10, 30, 50)
RETRIEVAL_DEPTH = 50
APP_CONFIGS = ("app", "app-chat", "app-keyword", "app-cosine")
DENSE = ("neural", "tfidf", "bm25")
COSINE_COLLECTION = "longmemeval_cosine"

# The official prompt for history-based answering without chain-of-thought,
# from LongMemEval src/generation/run_generation.py.
READER_PROMPT = (
    "I will give you several history chats between you and a user. Please answer "
    "the question based on the relevant chat history.\n\n\nHistory Chats:\n\n{}"
    "\n\nCurrent Date: {}\nQuestion: {}\nAnswer:"
)


# =========================================================== dataset
@dataclass(frozen=True)
class Unit:
    """One memory to ingest: a chat turn, or a whole session."""

    corpus_id: str           # official LongMemEval corpus id
    session_index: int       # position in the haystack
    turn_index: int          # 1-based within the session; 0 for a whole session
    date: datetime           # original session date
    text: str


def load_instances(path: str | Path) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path}: expected a non-empty JSON list of LongMemEval instances")
    required = {"question_id", "question_type", "question", "answer", "question_date",
                "haystack_session_ids", "haystack_dates", "haystack_sessions"}
    missing = required - set(data[0])
    if missing:
        raise ValueError(f"{path}: not a LongMemEval file, missing fields {sorted(missing)}")
    return data


def parse_date(value: str) -> datetime:
    return datetime.strptime(value, DATE_FORMAT)


def build_units(instance: Dict[str, Any], granularity: str = "turn", roles: str = "user") -> List[Unit]:
    """
    Corpus units with official ids (see run_retrieval.process_item_flat_index).

    Ids of non-evidence items that contain "answer" are renamed to "noans", so
    ``"answer" in corpus_id`` identifies evidence, exactly as upstream does.
    With ``roles="all"`` assistant turns are included too (not the official
    retrieval protocol; used for question answering).
    """
    if granularity not in ("turn", "session"):
        raise ValueError(f"unknown granularity: {granularity}")
    if roles not in ("user", "all"):
        raise ValueError(f"unknown roles: {roles}")

    def keep(turn):
        return roles == "all" or turn["role"] == "user"

    units: List[Unit] = []
    for index, (session_id, date_text, turns) in enumerate(zip(
            instance["haystack_session_ids"], instance["haystack_dates"], instance["haystack_sessions"])):
        date = parse_date(date_text)
        if granularity == "session":
            kept = [turn for turn in turns if keep(turn)]
            corpus_id = session_id
            if "answer" in session_id and not any(turn.get("has_answer") for turn in kept):
                corpus_id = session_id.replace("answer", "noans")
            units.append(Unit(corpus_id, index, 0, date, " ".join(t["content"] for t in kept)))
        else:
            for turn_index, turn in enumerate(turns, start=1):
                if not keep(turn):
                    continue
                corpus_id = f"{session_id}_{turn_index}"
                if "answer" in session_id and not turn.get("has_answer"):
                    corpus_id = corpus_id.replace("answer", "noans")
                units.append(Unit(corpus_id, index, turn_index, date, turn["content"]))
    return units


def correct_ids(units: Sequence[Unit]) -> List[str]:
    return sorted({unit.corpus_id for unit in units if "answer" in unit.corpus_id})


def counts_for_retrieval(instance: Dict[str, Any], roles: str = "user") -> bool:
    """Upstream averages skip abstention questions and questions without evidence."""
    if "_abs" in instance["question_id"]:
        return False
    return any(turn.get("has_answer") for session in instance["haystack_sessions"] for turn in session
               if roles == "all" or turn["role"] == "user")


def time_shift(instance: Dict[str, Any], now: datetime) -> timedelta:
    """
    Offset that puts the moment the question is asked at ``now``.

    Second Brain computes recency against the wall clock. Shifting every
    timestamp of an instance by the same amount makes it behave as if the
    question were asked on ``question_date`` without patching any code. A few
    instances contain sessions dated after ``question_date``; the latest date
    wins so that no memory lies in the future.
    """
    dates = [parse_date(instance["question_date"])]
    dates += [parse_date(value) for value in instance["haystack_dates"]]
    return now - max(dates)


# =========================================================== storage
class EvaluationStore:
    """A temporary directory holding one SQLite file per question and one Chroma index."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else Path(tempfile.mkdtemp(prefix="longmemeval_"))
        self.root.mkdir(parents=True, exist_ok=True)
        self._saved: Optional[Tuple[str, Any, Any]] = None
        self._count = 0

    def __enter__(self) -> "EvaluationStore":
        self._saved = (chroma_store.persist_dir, chroma_store._client, chroma_store._collection)
        chroma_store.persist_dir = str(self.root / "chroma")
        chroma_store._client = None
        chroma_store._collection = None
        return self

    def __exit__(self, *_exc) -> None:
        chroma_store.persist_dir, chroma_store._client, chroma_store._collection = self._saved
        shutil.rmtree(self.root, ignore_errors=True)

    def _reset_vectors(self) -> None:
        if chroma_store._client is not None:
            for name in (chroma_store.collection_name, COSINE_COLLECTION):
                with contextlib.suppress(Exception):
                    chroma_store._client.delete_collection(name)
        chroma_store._collection = None

    @contextlib.contextmanager
    def question(self) -> Iterator[Session]:
        """A fresh, empty database (and an empty vector index) for one instance."""
        if self._saved is None:
            raise RuntimeError("use EvaluationStore as a context manager")
        self._count += 1
        path = self.root / f"question_{self._count}.db"
        engine = create_engine(f"sqlite:///{path.as_posix()}")
        Base.metadata.create_all(engine)
        db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
        self._reset_vectors()
        try:
            db.add(User(username="longmemeval", password_hash="not-a-login"))
            db.commit()
            yield db
        finally:
            db.close()
            engine.dispose()
            path.unlink(missing_ok=True)


# =========================================================== ingestion
@dataclass
class Ingested:
    memory_ids: List[int]                 # chronological
    unit_of: Dict[int, int]               # memory id -> index into the unit list
    truncated: int = 0
    skipped_empty: int = 0


def ingest(db: Session, units: Sequence[Unit], shift: timedelta) -> Ingested:
    """
    Store units as memories, with the fields ``memory_crud.create_memory`` writes.

    Deviations, needed to keep one memory per benchmark item: the content hash
    covers the item's position (the app rejects identical content as a
    duplicate), content over the app's limit is truncated instead of rejected,
    and the knowledge graph is built only for the graph retrievers.
    """
    user = db.query(User).first()
    sessions: Dict[int, int] = {}
    result = Ingested(memory_ids=[], unit_of={})
    order = sorted(range(len(units)), key=lambda i: (units[i].date, units[i].session_index, units[i].turn_index))
    for unit_index in order:
        unit = units[unit_index]
        content = (unit.text or "").strip()
        if not content:
            result.skipped_empty += 1
            continue
        if len(content) > MAX_CONTENT_CHARS:
            content = content[:MAX_CONTENT_CHARS].strip()
            result.truncated += 1
        # Millisecond offsets keep turn order without moving a memory across a
        # day boundary, which the recency terms would notice.
        created_at = unit.date + shift + timedelta(milliseconds=unit.turn_index)
        session_id = sessions.get(unit.session_index)
        if session_id is None:
            chat = MemorySession(user_id=user.id, session_type="longmemeval",
                                 dominant_activity="chat", is_active=False,
                                 started_at=unit.date + shift)
            db.add(chat)
            db.flush()
            session_id = sessions[unit.session_index] = chat.id
        title = content[:80]
        memory = Memory(
            session_id=session_id,
            title=title,
            content=content,
            content_hash=hashlib.sha1(
                f"{unit.session_index}:{unit.turn_index}:{content.lower()}".encode("utf-8", "ignore")).hexdigest(),
            source_type="manual",
            app_source="Second Brain",
            topic_label="General",
            category="note",
            created_at=created_at,
        )
        db.add(memory)
        db.flush()
        db.add(SearchIndex(
            memory_id=memory.id,
            session_id=session_id,
            searchable_text=f"{memory.title} {memory.content} {memory.topic_label} ",
            tags_text="",
            app_source=memory.app_source,
            source_type=memory.source_type,
            topic_label=memory.topic_label,
            created_at=memory.created_at,
        ))
        result.memory_ids.append(memory.id)
        result.unit_of[memory.id] = unit_index
    db.commit()
    return result


def index_vectors(db: Session, memory_ids: Sequence[int], cosine: bool = False) -> None:
    """Embed and upsert memories the way ``embedding_worker._index_memory`` does."""
    if not memory_ids:
        return
    rows = {m.id: m for m in db.query(Memory).filter(Memory.id.in_(list(memory_ids))).all()}
    memories = [rows[mid] for mid in memory_ids]
    vectors = embedding_model.encode([f"{m.title}\n{m.topic_label}\n{m.content}" for m in memories])
    payload = dict(
        ids=[f"memory-{m.id}" for m in memories],
        embeddings=vectors,
        documents=[m.content for m in memories],
        metadatas=[{
            "memory_id": m.id,
            "session_id": m.session_id,
            "source_type": m.source_type,
            "app_source": m.app_source,
            "topic_label": m.topic_label,
            "created_at": m.created_at.isoformat() if m.created_at else "",
        } for m in memories],
    )
    chroma_store.upsert(**payload)
    if cosine:
        collection = chroma_store._client.get_or_create_collection(
            name=COSINE_COLLECTION, metadata={"hnsw:space": "cosine"})
        collection.upsert(**payload)


def build_research_layer(db: Session, memory_ids: Sequence[int], *, graph: bool = True,
                         spacy: bool = False, nli: bool = False) -> None:
    """Scores, temporal facts, contradictions and graph, in the order PersonalBrain-Bench uses."""
    from app.research.contradictions import contradiction_resolver
    from app.research.graph_builder import graph_builder
    from app.research.scoring import adaptive_memory_scorer
    from app.research.temporal import temporal_knowledge_graph

    scope = set(memory_ids)
    rows = {m.id: m for m in db.query(Memory).filter(Memory.id.in_(scope)).all()}
    chronological = [rows[mid] for mid in memory_ids]
    adaptive_memory_scorer.score_corpus(db, scope_ids=scope)
    for memory in chronological:
        facts = temporal_knowledge_graph.extract_facts(memory.content, use_neural=spacy)
        if facts:
            temporal_knowledge_graph.record_facts(
                db, facts, source_memory_id=memory.id, at=memory.created_at, scope_ids=scope)
    contradiction_resolver.resolve(db, memory_ids=sorted(scope), scope_ids=scope, use_neural=nli)
    db.commit()
    if graph:  # the slowest step, and only the graph retrievers read it
        graph_builder.build_all(
            db,
            [{"id": m.id, "title": m.title, "content": m.content, "created_at": m.created_at}
             for m in chronological],
            commit=True,
        )


# =========================================================== retrieval
def validate_config(name: str) -> None:
    if name in APP_CONFIGS:
        return
    mode, _, dense = name.partition(":")
    if mode not in MODES or dense not in DENSE:
        raise ValueError(f"unknown config {name!r}: use one of {APP_CONFIGS} or MODE:DENSE "
                         f"with MODE in {MODES} and DENSE in {DENSE}")


def needs_embeddings(name: str) -> bool:
    return name in ("app", "app-chat", "app-cosine") or name.endswith(":neural")


def needs_research_layer(name: str) -> bool:
    return name.partition(":")[0] in ("graph", "adaptive", "adaptive_graph")


def needs_graph(name: str) -> bool:
    return name.partition(":")[0] in ("graph", "adaptive_graph")


def config_depth(name: str) -> int:
    if name == "app-chat":
        # RAGPipeline.retrieve in its default "summary" mode.
        return settings.rag_context_limit
    return RETRIEVAL_DEPTH


def config_ks(name: str) -> List[int]:
    depth = config_depth(name)
    return sorted({k for k in KS if k <= depth} | {depth})


@contextlib.contextmanager
def graph_extractor(spacy: bool) -> Iterator[None]:
    """Pin the graph's entity extractor so results do not depend on what is installed."""
    previous = os.environ.get("GRAPH_EXTRACTOR")
    os.environ["GRAPH_EXTRACTOR"] = "spacy" if spacy else "rule"
    try:
        yield
    finally:
        if previous is None:
            del os.environ["GRAPH_EXTRACTOR"]
        else:
            os.environ["GRAPH_EXTRACTOR"] = previous


@contextlib.contextmanager
def embeddings_disabled() -> Iterator[None]:
    """Make the embedder unavailable, as on an install without requirements-semantic."""
    def unavailable(_texts):
        raise RuntimeError("Embedding model unavailable (disabled for this configuration)")

    embedding_model.encode = unavailable
    try:
        yield
    finally:
        del embedding_model.encode


@contextlib.contextmanager
def cosine_index() -> Iterator[None]:
    original = chroma_store.collection()
    chroma_store._collection = chroma_store._client.get_collection(COSINE_COLLECTION)
    try:
        yield
    finally:
        chroma_store._collection = original


def retrieve(db: Session, question: str, name: str) -> List[int]:
    """Ranked memory ids for one configuration."""
    depth = config_depth(name)
    if name == "app":
        return [r["memory"].id for r in semantic_search_engine.hybrid_search(db, question, limit=depth)]
    if name == "app-chat":
        return [item["memory_id"] for item in rag_pipeline.retrieve(db, question, "summary")]
    if name == "app-keyword":
        with embeddings_disabled():
            return [r["memory"].id for r in semantic_search_engine.hybrid_search(db, question, limit=depth)]
    if name == "app-cosine":
        with cosine_index():
            return [r["memory"].id for r in semantic_search_engine.hybrid_search(db, question, limit=depth)]
    mode, _, dense = name.partition(":")
    results = adaptive_retrieval.retrieve(
        db, question, limit=depth, mode=mode, dense_backend=None if dense == "neural" else dense)
    used = adaptive_retrieval.last_trace.get("stages", {}).get("dense_backend")
    if used != dense:
        raise RuntimeError(f"{name}: the retriever fell back to the {used!r} dense backend")
    return [r["memory_id"] for r in results]


def semantic_diagnostics(db: Session, question: str, ingested: Ingested,
                         units: Sequence[Unit]) -> Dict[str, Any]:
    """
    How much the live path's semantic score can contribute.

    The live index uses Chroma's default squared-L2 distance, and the search
    engine scores a hit ``max(0, 1 - distance)``. On unit vectors that is
    ``max(0, 2 * cosine - 1)``: every hit with cosine at or below 0.5 scores 0.
    """
    vector = embedding_model.encode([question])[0]
    raw = chroma_store.query(vector, n_results=len(ingested.memory_ids))
    ids = [int(v.replace("memory-", "")) for v in raw["ids"][0]]
    positive = {mid for mid, distance in zip(ids, raw["distances"][0]) if 1.0 - float(distance) > 0}
    correct = {mid for mid in ingested.memory_ids if "answer" in units[ingested.unit_of[mid]].corpus_id}
    return {
        "top8_positive_semantic": sum(mid in positive for mid in ids[:8]),
        "evidence_memories": len(correct),
        "evidence_positive_semantic": len(correct & positive),
    }


# =========================================================== scoring
def score_ranking(rankings: List[int], units: Sequence[Unit], granularity: str,
                  ks: Sequence[int]) -> Dict[str, Dict[str, float]]:
    """LongMemEval recall_any / recall_all / ndcg_any at each k."""
    corpus_ids = [unit.corpus_id for unit in units]
    targets = correct_ids(units)
    metrics: Dict[str, Dict[str, float]] = {"session": {}}
    if granularity == "turn":
        metrics["turn"] = {}

    def put(level, k, values):
        recall_any, recall_all, ndcg_any = values
        metrics[level][f"recall_any@{k}"] = float(recall_any)
        metrics[level][f"recall_all@{k}"] = float(recall_all)
        metrics[level][f"ndcg_any@{k}"] = float(ndcg_any)

    for k in ks:
        if granularity == "turn":
            put("turn", k, eval_utils.evaluate_retrieval(rankings, targets, corpus_ids, k=k))
            put("session", k, eval_utils.evaluate_retrieval_turn2session(rankings, targets, corpus_ids, k=k))
        else:
            put("session", k, eval_utils.evaluate_retrieval(rankings, targets, corpus_ids, k=k))
    return metrics


def evaluate_instance(store: EvaluationStore, instance: Dict[str, Any], configs: Sequence[str],
                      *, granularity: str = "turn", roles: str = "user",
                      spacy: bool = False, nli: bool = False) -> Dict[str, Any]:
    units = build_units(instance, granularity, roles)
    now = datetime.utcnow()
    record: Dict[str, Any] = {
        "question_id": instance["question_id"],
        "question_type": instance["question_type"],
        "counted": counts_for_retrieval(instance, roles),
        "n_units": len(units),
        "n_correct": len(correct_ids(units)),
        "configs": {},
    }
    with graph_extractor(spacy), store.question() as db:
        started = time.perf_counter()
        ingested = ingest(db, units, time_shift(instance, now))
        embed = any(needs_embeddings(c) for c in configs)
        if embed:
            index_vectors(db, ingested.memory_ids, cosine="app-cosine" in configs)
        record["ingest_seconds"] = round(time.perf_counter() - started, 3)
        record["truncated"] = ingested.truncated
        record["skipped_empty"] = ingested.skipped_empty
        if any(needs_research_layer(c) for c in configs):
            started = time.perf_counter()
            build_research_layer(db, ingested.memory_ids, graph=any(needs_graph(c) for c in configs),
                                 spacy=spacy, nli=nli)
            record["research_layer_seconds"] = round(time.perf_counter() - started, 3)
        if embed and ("app" in configs or "app-chat" in configs):
            record["diagnostics"] = semantic_diagnostics(db, instance["question"], ingested, units)

        for name in configs:
            started = time.perf_counter()
            ranked = retrieve(db, instance["question"], name)
            elapsed = (time.perf_counter() - started) * 1000
            rankings = [ingested.unit_of[mid] for mid in ranked]
            record["configs"][name] = {
                "latency_ms": round(elapsed, 2),
                "metrics": score_ranking(rankings, units, granularity, config_ks(name)),
                "ranked": [units[i].corpus_id for i in rankings],
            }
    return record


def aggregate(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Averages over counted instances, overall and per question type."""
    counted = [r for r in records if r["counted"]]

    def mean(values):
        return round(sum(values) / len(values), 4) if values else None

    def table(rows, name):
        out: Dict[str, Any] = {"n": len(rows)}
        if rows:
            for level, metrics in rows[0]["configs"][name]["metrics"].items():
                out[level] = {key: mean([r["configs"][name]["metrics"][level][key] for r in rows])
                              for key in metrics}
        return out

    names = list(records[0]["configs"]) if records else []
    types = sorted({r["question_type"] for r in counted})
    summary: Dict[str, Any] = {}
    for name in names:
        latencies = sorted(r["configs"][name]["latency_ms"] for r in records)
        summary[name] = {
            "overall": table(counted, name),
            "by_question_type": {t: table([r for r in counted if r["question_type"] == t], name) for t in types},
            "latency_ms_median": latencies[len(latencies) // 2] if latencies else None,
        }

    result = {"instances": len(records), "counted": len(counted), "configs": summary}
    diagnosed = [r["diagnostics"] for r in counted if "diagnostics" in r]
    if diagnosed:
        result["semantic_diagnostics"] = {
            "instances": len(diagnosed),
            "mean_top8_hits_with_positive_semantic_score": mean([d["top8_positive_semantic"] for d in diagnosed]),
            "evidence_with_positive_semantic_score": mean(
                [d["evidence_positive_semantic"] / d["evidence_memories"]
                 for d in diagnosed if d["evidence_memories"]]),
        }
    return result


# =========================================================== question answering
def app_prompt(db: Session, question: str, shift: timedelta) -> List[Dict[str, str]]:
    """The messages the chat would send for a new conversation."""
    items = rag_pipeline.retrieve(db, question, "summary")
    for item in items:
        if item["timestamp"] is not None:
            # Show the original dates, without the millisecond turn offsets.
            item["timestamp"] = (item["timestamp"] - shift).replace(microsecond=0)
    from app.prompts.memory_prompt import memory_prompt_builder

    # The chat stores the question before reading the history, so it is included.
    return memory_prompt_builder.build(question, items, [{"role": "user", "content": question}], "summary")


def reader_prompt(db: Session, instance: Dict[str, Any], ingested: Ingested, units: Sequence[Unit],
                  top_sessions: int, max_chars: int) -> List[Dict[str, str]]:
    """LongMemEval's prompt over the full sessions that the live search surfaces."""
    ranked = retrieve(db, instance["question"], "app")
    chosen: List[int] = []
    for mid in ranked:
        index = units[ingested.unit_of[mid]].session_index
        if index not in chosen:
            chosen.append(index)
        if len(chosen) == top_sessions:
            break
    sessions = sorted(chosen, key=lambda i: parse_date(instance["haystack_dates"][i]))
    history = ""
    for number, index in enumerate(sessions, start=1):
        text = "".join(f"\n\n{turn['role']}: {turn['content'].strip()}"
                       for turn in instance["haystack_sessions"][index])
        history += "\n### Session {}:\nSession Date: {}\nSession Content:\n{}\n".format(
            number, instance["haystack_dates"][index], text)
    content = READER_PROMPT.format(history[:max_chars], instance["question_date"], instance["question"])
    return [{"role": "user", "content": content}]


def hypothesis_messages(store: EvaluationStore, instance: Dict[str, Any], *, reader: str, roles: str,
                        granularity: str, top_sessions: int, max_chars: int) -> List[Dict[str, str]]:
    """Ingest one instance and build the prompt for its question."""
    units = build_units(instance, granularity, roles)
    shift = time_shift(instance, datetime.utcnow())
    with store.question() as db:
        ingested = ingest(db, units, shift)
        index_vectors(db, ingested.memory_ids)
        if reader == "app":
            return app_prompt(db, instance["question"], shift)
        return reader_prompt(db, instance, ingested, units, top_sessions, max_chars)


async def generate_answer(messages: List[Dict[str, str]], *, reader: str, num_ctx: int) -> str:
    """
    Ask the configured model. Unlike ``llm_client.stream``, never substitute the
    offline fallback text for a model reply: an error is raised instead.

    ``reader="app"`` calls the model exactly as the chat does. The LongMemEval
    reader uses temperature 0 and, on Ollama, a context window large enough for
    full sessions.
    """
    from app.llm.llm_client import llm_client

    if reader == "app":
        stream = llm_client._stream_ollama if llm_client.is_ollama() else llm_client._stream_openai
        answer = "".join([token async for token in stream(messages)])
    elif llm_client.is_ollama():
        import httpx

        base = llm_client._ollama_base()
        payload = {"model": await llm_client.resolve_model(), "messages": messages, "stream": False,
                   "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": 500}}
        async with httpx.AsyncClient(timeout=600.0) as client:
            response = await client.post(f"{base}/api/chat", json=payload)
            response.raise_for_status()
            answer = response.json()["message"]["content"]
    else:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.openai_api_key or "none",
                             base_url=settings.openai_base_url or None)
        completion = await client.chat.completions.create(
            model=settings.openai_model, messages=messages, temperature=0, max_tokens=500)
        answer = completion.choices[0].message.content or ""
    answer = answer.strip()
    if not answer:
        raise RuntimeError("the model returned an empty answer")
    return answer
