"""
Adaptive temporal personal knowledge graph: time resolution, extraction, the
consolidation and conflict policy, provenance through the database, the user's
controls, and the chat path.
"""
import asyncio
import uuid
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.dependencies import get_current_user
from app.database.init_db import init_database
from app.database.session import SessionLocal
from app.research_main import app
from app.models.personal_graph import PKGAssertion
from app.models.user import User
from app.personal_graph import store
from app.personal_graph.claims import SELF
from app.personal_graph.consolidate import POLICIES, consolidate
from app.personal_graph.evaluate_cases import evaluate
from app.personal_graph.extract import extract
from app.personal_graph.query import answer
from app.personal_graph.timeparse import find_times, format_time
from app.prompts.memory_prompt import format_graph
from app.services import memory_crud


def said(*statements, names=()):
    claims = []
    for index, (date, text) in enumerate(statements):
        claims += extract(text, recorded_at=datetime.fromisoformat(date), names=names, source_id=index)
    return claims


def ask(question, claims, date, policy="full"):
    return answer(question, claims, policy=POLICIES[policy], as_of=datetime.fromisoformat(date))


@pytest.fixture()
def db():
    init_database()
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def user(db):
    """A fresh user per test, so graphs never leak between tests."""
    person = User(username=f"pkg-{uuid.uuid4().hex[:10]}", password_hash="x")
    db.add(person)
    db.commit()
    db.refresh(person)
    return person


def remember(db, user, text, source_type="manual"):
    memory = memory_crud.create_memory(db, user.id, f"{text} [{user.username}]", title=text[:80])
    if source_type != "manual":
        memory.source_type = source_type
        db.commit()
    return memory


# ----------------------------------------------------------------- time
@pytest.mark.parametrize("text, expected", [
    ("I went yesterday", "7 May 2025"),
    ("We adopted him two weeks ago", "24 April 2025"),
    ("I finished it last month", "April 2025"),
    ("I learnt that last year", "2024"),
    ("Back in January I joined", "January 2025"),
    ("Presenting this Friday", "9 May 2025"),
    ("It was last Saturday", "3 May 2025"),
])
def test_relative_times_resolve_against_the_day_said(text, expected):
    anchor = datetime(2025, 5, 8, 14, 0)           # a Thursday
    ref = find_times(text, anchor)[0]
    assert format_time(ref.start, ref.precision, anchor) == expected


# ----------------------------------------------------------- extraction
def test_extraction_records_the_qualifiers_that_matter():
    claim = said(("2025-06-02", "This week I'm drinking green tea because of a cold."))[0]
    assert (claim.relation, claim.value, claim.temporary) == ("drinks", "green tea", True)
    assert claim.valid_to == datetime(2025, 6, 9)
    hedged = said(("2025-03-09", "I think I might join Accenture."))[0]
    assert hedged.hedged and hedged.relation == "employer"
    condition = said(("2025-01-08", "At home I use Linux."))[0]
    assert (condition.relation, condition.condition) == ("os", "home")


@pytest.mark.parametrize("text, expected", [
    ("I moved from Pune to Chennai.", ("residence", "Chennai")),
    ("The deadline has been extended to 15 July.", ("attr:deadline", "15 July")),
    ("I live in Chennai and work at Zoho.", ("residence", "Chennai")),
    ("I've switched from Java to Go.", ("coding_language", "Go")),
    ("I like hiking and swimming.", ("likes", "hiking and swimming")),
])
def test_everyday_phrasings(text, expected):
    assert expected in [(c.relation, c.value) for c in said(("2025-04-10", text))]


def test_questions_and_other_peoples_statements_are_not_learned():
    assert said(("2025-01-01", "Where do I live in Chennai?")) == []
    assert said(("2025-01-01", "did i tell you i moved to Chennai")) == []
    assert all(c.relation != "employer" for c in said(("2025-01-01", "My brother works at Google.")))


# ------------------------------------------------------ consolidation policy
def test_a_change_supersedes_and_keeps_history():
    claims = said(("2025-01-10", "I live in Pune."), ("2025-06-02", "I just moved to Bengaluru."))
    facts = {f.value: f for f in consolidate(claims, as_of=datetime(2025, 7, 1))}
    assert facts["Bengaluru"].status == "current"
    assert facts["Pune"].status == "superseded" and facts["Pune"].valid_to == datetime(2025, 6, 2)
    assert ask("Where did I live before Bengaluru?", claims, "2025-07-01").values == ["Pune"]


def test_disagreement_about_the_same_period_is_reported_not_resolved():
    claims = said(("2025-04-01", "My favorite color is blue."), ("2025-04-01", "My favorite color is green."))
    result = ask("What is my favorite color?", claims, "2025-04-02")
    assert result.outcome == "conflict" and set(result.values) == {"blue", "green"}
    assert ask("What is my favorite color?", claims, "2025-04-02", "temporal_graph").outcome == "answer"


def test_immutable_facts_conflict_however_far_apart():
    claims = said(("2024-01-01", "My birthday is 3 March."), ("2025-05-12", "My birthday is 5 April."))
    assert ask("When is my birthday?", claims, "2025-06-01").outcome == "conflict"


def test_a_correction_retracts_instead_of_superseding():
    claims = said(("2025-02-01", "My sister's name is Priya."),
                  ("2025-02-01", "Sorry, I meant my sister's name is Divya."))
    facts = {f.value: f.status for f in consolidate(claims, as_of=datetime(2025, 3, 1))}
    assert facts == {"Priya": "retracted", "Divya": "current"}


def test_temporary_values_expire_back_to_the_standing_one():
    claims = said(("2024-01-01", "I live in Chennai."), ("2025-03-01", "I'm staying in Delhi for a month."))
    assert ask("Where am I staying right now?", claims, "2025-03-15").values == ["Delhi"]
    assert ask("Where do I live?", claims, "2025-06-01").values == ["Chennai"]


def test_hedged_claims_do_not_displace_firm_ones():
    claims = said(("2025-01-07", "I work at Wipro."), ("2025-03-09", "I think I might join Accenture."))
    assert ask("Where do I work?", claims, "2025-04-01").values == ["Wipro"]


def test_corroboration_raises_confidence_and_keeps_every_source():
    claims = said(("2025-01-07", "I'm vegetarian."), ("2025-02-07", "I'm vegetarian, so no fish."))
    fact, = [f for f in consolidate(claims, as_of=datetime(2025, 3, 1)) if f.relation == "diet"]
    assert fact.support == 2 and fact.sources == [0, 1] and fact.confidence > 0.9


def test_delayed_report_about_the_past_does_not_overwrite_the_present():
    claims = said(("2025-06-01", "I live in Hyderabad."), ("2025-07-15", "Last year I was living in Kochi."))
    assert ask("Where do I live?", claims, "2025-08-01").values == ["Hyderabad"]


def test_record_time_and_valid_time_answer_different_questions():
    claims = said(("2025-03-20", "Back in January I joined a gym."))
    assert ask("When did I join the gym?", claims, "2025-06-01").values == ["January 2025"]
    assert ask("When did I tell you that I joined a gym?", claims, "2025-06-01").values == ["20 March 2025"]


def test_controlled_development_cases_do_not_regress():
    report = evaluate("dev")["systems"]
    assert report["full"]["accuracy"] == 1.0
    assert report["full"]["accuracy"] >= max(r["accuracy"] for r in report.values())


# ------------------------------------------------------- store and controls
def test_graph_keeps_provenance_and_reads_only_user_authored_text(db, user):
    mine = remember(db, user, "I live in Pune.")
    remember(db, user, "I live in Atlantis.", source_type="screen")   # someone else's "I"
    graph = store.graph(db, user.id)
    facts = [f for f in graph["facts"] if f["relation"] == "residence"]
    assert [f["value"] for f in facts] == ["Pune"] and facts[0]["sources"] == [mine.id]
    result = store.ask(db, user.id, "Where do I live?")
    assert result["outcome"] == "answer" and result["sources"][0]["memory_id"] == mine.id


def test_deleting_the_source_removes_the_fact_and_purge_removes_the_claim(db, user):
    memory = remember(db, user, "I work at Zoho.")
    assert store.ask(db, user.id, "Where do I work?")["values"] == ["Zoho"]
    memory_crud.delete_memory(db, memory.id)                      # soft: excluded at read
    assert store.ask(db, user.id, "Where do I work?")["outcome"] == "abstain"
    second = remember(db, user, "I work at Freshworks.")
    store.graph(db, user.id)
    memory_crud.delete_memory(db, second.id, hard=True)           # purge: rows gone too
    assert db.query(PKGAssertion).filter(PKGAssertion.source_memory_id == second.id).count() == 0


def test_editing_a_memory_is_read_again(db, user):
    memory = remember(db, user, "I drive a Maruti Swift.")
    assert store.ask(db, user.id, "What do I drive?")["values"] == ["Maruti Swift"]
    memory_crud.update_memory(db, memory.id, content=f"I drive a Tata Nexon. [{user.username}]")
    assert store.ask(db, user.id, "What do I drive?")["values"] == ["Tata Nexon"]


def _claim_id(db, user, value):
    return next(f["claim_ids"][0] for f in store.graph(db, user.id)["facts"] if f["value"] == value)


def test_correct_confirm_reject_and_retention(db, user):
    remember(db, user, "My favorite color is blue.")
    remember(db, user, "My favorite color is green.")
    question = "What is my favorite color?"
    assert store.ask(db, user.id, question)["outcome"] == "conflict"
    store.confirm(db, user.id, _claim_id(db, user, "green"))
    assert store.ask(db, user.id, question)["values"] == ["green"]
    store.correct(db, user.id, _claim_id(db, user, "green"), "teal")
    assert store.ask(db, user.id, question)["values"] == ["teal"]
    store.set_retention(db, user.id, _claim_id(db, user, "teal"), expires_at=datetime(2000, 1, 1))
    assert store.ask(db, user.id, question)["values"] != ["teal"]

    remember(db, user, "I'm allergic to dust.")
    store.reject(db, user.id, _claim_id(db, user, "dust"))
    assert store.ask(db, user.id, "What am I allergic to?")["outcome"] == "abstain"
    with pytest.raises(store.ClaimNotFoundError):
        store.reject(db, user.id, 10**9)


def test_api_round_trip(user):
    def _user():
        session = SessionLocal()
        try:
            return session.query(User).filter(User.id == user.id).first()
        finally:
            session.close()

    app.dependency_overrides[get_current_user] = _user
    try:
        with TestClient(app) as client:
            stored = client.post("/api/pkg/statements", json={"text": "I'm learning Rust."}).json()
            assert stored["stored"] and stored["claims"][0]["value"] == "Rust"
            result = client.post("/api/pkg/ask", json={"question": "What am I learning?"}).json()
            assert result["values"] == ["Rust"]
            claim = result["facts"][0]["claim_ids"][0]
            assert client.post(f"/api/pkg/claims/{claim}/retention", json={"pinned": True}).json() == {"ok": True}
            assert client.get("/api/pkg/graph").json()["facts"][0]["pinned"]
            assert client.post("/api/pkg/claims/999999999/reject").status_code == 404
            assert client.post("/api/pkg/statements", json={"text": "nice weather"}).json()["stored"] is False
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# --------------------------------------------------------------------- chat
def test_chat_learns_statements_and_answers_from_the_graph(db, user, monkeypatch):
    from app.embeddings.embedding_model import embedding_model
    from app.llm.llm_client import llm_client
    from app.rag.pipeline import rag_pipeline

    def no_embedder(texts):
        raise RuntimeError("no embedding model in tests")   # keyword retrieval only

    async def offline(*args, **kwargs):
        raise RuntimeError("no model in tests")
        yield  # pragma: no cover

    prompts = []
    real_stream = llm_client.stream

    def spy(messages, context, fallback_answer=None):
        prompts.append(messages)
        return real_stream(messages, context, fallback_answer)

    monkeypatch.setattr(embedding_model, "encode", no_embedder)
    monkeypatch.setattr(llm_client, "_stream_ollama", offline)
    monkeypatch.setattr(llm_client, "_stream_openai", offline)
    monkeypatch.setattr(llm_client, "stream", spy)

    async def chat(message):
        return "".join([e["token"] async for e in rag_pipeline.answer_stream(db, user.id, message, None, "summary")
                        if e["type"] == "token"])

    # Voice sends reply instructions with the words; they are not part of the statement.
    asyncio.run(chat(f"I live in Mysuru now, and my username is {user.username}.\n\nReply in English."))
    assert all("Reply in" not in m["content"] for m in store.ask(db, user.id, "Where do I live?")["sources"])
    reply = asyncio.run(chat("Where do I live?"))
    assert "Mysuru" in reply and "memory graph" in reply
    assert "Memory graph" in prompts[-1][1]["content"] and "home: Mysuru [current" in prompts[-1][1]["content"]


def test_streaming_chat_sends_references_over_the_socket(db, user, monkeypatch):
    from app.auth.security import create_access_token
    from app.embeddings.embedding_model import embedding_model
    from app.llm.llm_client import llm_client
    from app.streaming.chat_stream import router

    async def offline(*args, **kwargs):
        raise RuntimeError("no model in tests")
        yield  # pragma: no cover

    def no_embedder(texts):
        raise RuntimeError("no embedding model in tests")

    monkeypatch.setattr(embedding_model, "encode", no_embedder)
    monkeypatch.setattr(llm_client, "_stream_ollama", offline)
    monkeypatch.setattr(llm_client, "_stream_openai", offline)
    remember(db, user, "I live in Madurai.")

    chat_app = FastAPI()
    chat_app.include_router(router)
    token, _ = create_access_token(user.username)
    with TestClient(chat_app) as client, client.websocket_connect(f"/ws/chat?token={token}") as socket:
        socket.receive_json()
        socket.send_json({"question": "Where do I live?"})
        events = []
        while not events or events[-1]["type"] != "done":
            events.append(socket.receive_json())
    references = next(e for e in events if e["type"] == "references")["items"]
    assert references and isinstance(references[0]["timestamp"], str)
    assert "Madurai" in "".join(e.get("token", "") for e in events)


def test_prompt_block_tells_the_model_about_conflicts_and_gaps():
    assert format_graph(None) == ""
    block = format_graph({"relations": ["pet:dog"], "facts": [], "history": [], "outcome": "abstain"})
    assert "do not guess" in block
