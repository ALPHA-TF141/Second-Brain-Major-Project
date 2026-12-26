"""The assistant's read-only view of the app: what it may see, and what it must never see."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.assistant import access
from app.assistant import app_context as assistant
from app.database.init_db import Base
from app.models.memory import Memory
from app.models.setting import Setting
from app.models.user import User
from app.models.capture import MemorySession
from app.models.connector import ConnectorCredential
from app.models.session import UserSession
from app.prompts.memory_prompt import memory_prompt_builder


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    alice = User(username="alice", password_hash="SECRET-HASH-ALICE")
    bob = User(username="bob", password_hash="SECRET-HASH-BOB")
    session.add_all([alice, bob])
    session.commit()
    s1 = MemorySession(user_id=alice.id, session_type="inspection", is_active=False)
    session.add(s1)
    session.commit()
    session.add_all([
        Memory(session_id=s1.id, title="Alice note", content="Alice studies normal forms.",
               content_hash="h1", source_type="manual"),
        Memory(session_id=s1.id, title="Second", content="Another note.", content_hash="h2",
               source_type="manual"),
    ])
    session.add_all([
        Setting(user_id=alice.id, key="theme", value="dark"),
        Setting(user_id=alice.id, key="openai_api_key", value="sk-live-XYZ"),
        Setting(user_id=bob.id, key="theme", value="light"),
    ])
    session.add(ConnectorCredential(user_id=alice.id, service_key="gmail", service_name="Gmail", secret_payload="OAUTH-TOKEN-XYZ"))
    session.add(UserSession(user_id=alice.id, token_jti="JTI-SECRET-123"))
    session.commit()
    yield session
    session.close()


def _alice(db):
    return db.query(User).filter(User.username == "alice").one().id


def test_credential_and_session_tables_are_never_read(db):
    catalog = {entry["name"]: entry for entry in access.table_catalog()}
    assert catalog["users"]["denied"] and catalog["users"]["columns"] == []
    assert catalog["connector_credentials"]["denied"]
    assert catalog["sessions"]["denied"]
    counts = access.table_counts(db, _alice(db))
    assert "users" not in counts and "sessions" not in counts
    assert access.sample_rows(db, _alice(db), "connector_credentials") == []


def test_secret_columns_are_dropped_from_every_table(db):
    for entry in access.table_catalog():
        for column in entry["columns"]:
            assert not access.SECRET_COLUMN.search(column), (entry["name"], column)


def test_secret_setting_values_are_redacted_and_other_settings_kept(db):
    rows = access.sample_rows(db, _alice(db), "settings")
    by_key = {row["key"]: row["value"] for row in rows}
    assert by_key["openai_api_key"] == access.REDACTED
    assert by_key["theme"] == "dark"
    assert "sk-live-XYZ" not in str(rows)


def test_user_scoped_tables_show_only_the_signed_in_user(db):
    bob = db.query(User).filter(User.username == "bob").one().id
    assert access.table_counts(db, bob)["settings"] == 1
    rows = access.sample_rows(db, bob, "settings")
    assert [row["value"] for row in rows] == ["light"]


def test_no_hash_or_token_text_reaches_any_answer_context(db):
    ctx = assistant.build(db, _alice(db), "What is in the database tables and rows?")
    assert ctx is not None
    for leaked in ("SECRET-HASH", "OAUTH-TOKEN", "JTI-SECRET", "sk-live-XYZ"):
        assert leaked not in ctx["text"]
        assert leaked not in ctx["fallback"]


def test_personal_questions_do_not_trigger_app_context(db):
    assert assistant.build(db, _alice(db), "What did I study yesterday?") is None
    assert assistant.build(db, _alice(db), "Where do I live?") is None


def test_app_questions_trigger_app_context(db):
    assert assistant.is_app_question("Which modules does this app have?")
    assert assistant.is_app_question("How many memories do I have?")
    assert assistant.is_app_question("Show me the memories table")
    assert not assistant.is_app_question("I like green tea")


def test_counts_question_is_answered_from_the_database(db):
    ctx = assistant.build(db, _alice(db), "How many memories do I have?")
    assert ctx["counts"]["memories"] == 2
    assert ctx["fallback"] == "You have 2 memories stored in the app (table memories)."


def test_table_question_includes_sample_rows_without_secrets(db):
    ctx = assistant.build(db, _alice(db), "What rows are in the memories table?")
    assert "memories" in ctx["tables"]
    assert "Alice studies normal forms." in ctx["text"]


def test_module_question_lists_matching_modules(db):
    ctx = assistant.build(db, _alice(db), "What does the screenshot_service module do?")
    assert any(path.endswith("screenshot_service.py") for path in ctx["modules"])


def test_module_catalogue_lists_backend_and_frontend_modules():
    modules = [entry["module"] for entry in access.module_catalogue()]
    assert "backend/app/rag/pipeline.py" in modules
    assert any(path.startswith("src/") for path in modules)


def test_prompt_carries_app_context_only_when_given():
    plain = memory_prompt_builder.build("Hi", [], [], "summary")
    assert "App and database context" not in plain[1]["content"]
    with_app = memory_prompt_builder.build("How many memories?", [], [], "summary",
                                           app_context="memories: 2")
    assert "App and database context (read-only):\nmemories: 2" in with_app[1]["content"]


def test_chat_pipeline_sends_app_context_to_the_model(db, monkeypatch):
    """End to end: an app question reaches the model with the read-only context,
    and a personal question does not."""
    import asyncio

    from app.llm.llm_client import llm_client
    from app.rag.pipeline import rag_pipeline

    sent = []

    async def capture(messages, fallback_context, fallback_answer=None):
        sent.append(messages)
        yield "ok"

    monkeypatch.setattr(llm_client, "stream", capture)
    alice = _alice(db)

    async def run(question):
        events = []
        async for event in rag_pipeline.answer_stream(db, alice, question, None, "summary"):
            events.append(event)
        return events

    events = asyncio.run(run("How many memories do I have?"))
    assert events[-1]["type"] == "done"
    assert "App and database context (read-only)" in sent[-1][1]["content"]
    assert "memories: 2" in sent[-1][1]["content"]

    asyncio.run(run("Where did I study last week?"))
    assert "App and database context" not in sent[-1][1]["content"]
