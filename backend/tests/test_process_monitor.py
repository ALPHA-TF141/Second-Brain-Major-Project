"""Process Monitor: trace store, step executor, probes and API contract.

These tests pin the properties the page depends on:

*   stage history is per pipeline, ordered, and keeps the latest attempt
*   identical events de-duplicate, but failures and operator actions are
    always visible
*   the ring buffer is bounded and SSE subscribers receive new events
*   every route answers with a valid token and rejects a missing one
*   the single-step executor works without a display (synthetic frame)
"""
from datetime import datetime

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.dependencies import get_current_user
from app.database.init_db import Base
from app.database.session import get_db
from app.models.capture import MemorySession, Screenshot
from app.models.memory import Memory
from app.models.user import User
from app.routes.process import router
from app.trace.clock import clock
from app.trace.event import PIPELINES, stage_label
from app.trace.recorder import trace
from app.trace.store import TraceStore


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


@pytest.fixture
def user(db):
    row = User(username="monitor", password_hash="x")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.fixture
def store():
    return TraceStore()


@pytest.fixture(autouse=True)
def clean_singletons(monkeypatch):
    """Isolate the two process-wide caches the step executor relies on."""
    from app.trace import store as store_module

    store_module.trace_store.clear()

    from app.trace import screen_pipeline

    from app.capture.screenshot_service import ScreenshotService

    # CaptureFrame re-creates the service per call; reset the hash cache that
    # decides "this frame is unchanged" between calls.
    monkeypatch.setattr(ScreenshotService, "last_hash", "", raising=False)
    yield
    store_module.trace_store.clear()


@pytest.fixture
def client(db, user):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


# ----------------------------------------------------------------- catalogue
def test_catalogue_stage_order_is_the_pipeline():
    screen = next(item for item in PIPELINES if item["key"] == "screen")
    assert screen["stages"] == ["frame_captured", "ocr_text", "chunks", "memory", "embedding"]


def test_stage_labels_have_a_human_fallback():
    assert stage_label("ocr_text") == "OCR text extraction"
    assert stage_label("some_new_stage") == "Some new stage"


# --------------------------------------------------------------------- store
def test_run_keeps_latest_attempt_per_stage(store):
    trace_store, _ = store, None
    trace_store.record("screen", "frame_captured", "ok", data={"screenshot_id": 1}, run_id="run-a")
    trace_store.record("screen", "ocr_text", "ok", data={"screenshot_id": 1}, run_id="run-a")
    trace_store.record("screen", "ocr_text", "failed", data={"screenshot_id": 1}, run_id="run-a",
                       message="tesseract missing")

    run = trace_store.latest_run("screen")
    assert run["run_id"] == "run-a"
    assert run["stages"]["frame_captured"]["status"] == "ok"
    # The latest attempt wins, and the failure is still a separate event row.
    assert run["stages"]["ocr_text"]["status"] == "failed"
    assert [event["status"] for event in trace_store.snapshot()].count("failed") == 1


def test_identical_events_dedupe_but_failures_repeat(store):
    store.record("screen", "frame_captured", "ok", data={"screenshot_id": 7}, run_id="r")
    store.record("screen", "frame_captured", "ok", data={"screenshot_id": 7}, run_id="r")
    store.record("screen", "frame_captured", "failed", data={"screenshot_id": 7}, run_id="r")
    store.record("screen", "frame_captured", "failed", data={"screenshot_id": 7}, run_id="r")

    statuses = [event["status"] for event in store.snapshot()]
    assert statuses == ["ok", "failed", "failed"]


def test_operator_actions_are_never_deduped(store):
    store.record("system", "demo_data", "ok", data={"session_id": 3}, run_id="system:monitor")
    store.record("system", "demo_data", "ok", data={"session_id": 3}, run_id="system:monitor")
    store.record("screen", "run_started", "running", data={"session_id": 3}, run_id="screen:sweep")
    store.record("screen", "run_started", "running", data={"session_id": 3}, run_id="screen:sweep")
    assert len(store.snapshot()) == 4


def test_run_history_is_newest_first_and_bounded(store):
    for index in range(50):
        store.record("screen", "frame_captured", "ok", data={"screenshot_id": index},
                     run_id=f"run-{index}")
    runs = store.runs("screen")
    assert len(runs) <= 40
    assert runs[0]["run_id"] == "run-49"


def test_payloads_are_bounded_and_json_safe(store):
    event = store.record("social", "fetch", "ok", data={"text": "x" * 5000},
                         value={"nested": list(range(100))}, run_id="s")
    assert len(event["data"]["text"]) <= 760
    assert isinstance(event["data"]["text"], str)
    assert len(event["value"]["nested"]) == 30


def test_subscribers_receive_new_events(store):
    queue = store.subscribe()
    event = store.record("rag", "retrieval", "ok", data={"query": "normalization"}, run_id="q")
    assert queue.get_nowait()["id"] == event["id"]
    store.unsubscribe(queue)
    assert store.subscriber_count() == 0


def test_reset_clears_history_for_one_pipeline(store):
    store.record("screen", "frame_captured", "ok", data={"screenshot_id": 1}, run_id="a")
    store.record("rag", "retrieval", "ok", data={"query": "x"}, run_id="b")
    store.reset_run("screen")
    assert store.latest_run("screen") is None
    assert store.latest_run("rag") is not None


def test_clock_offsets_are_monotonic():
    first = clock.now()
    clock.mark("test marker")
    second = clock.now()
    assert second >= first
    assert clock.snapshot()["markers"]


# ---------------------------------------------------------------------- API
def test_trace_route_lists_every_pipeline(client):
    body = client.get("/api/process/trace").json()
    keys = [pipeline["key"] for pipeline in body["pipelines"]]
    assert keys[0] == "screen"
    assert {"mail", "social", "voice", "rag", "research"} <= set(keys)
    assert "clock" in body["meta"]
    assert "os" in body["hardware"]


def test_pulse_reports_real_table_counts(client, db, user):
    db.add(MemorySession(user_id=user.id, session_type="study", is_active=False))
    db.commit()
    tables = client.get("/api/process/pulse").json()["tables"]
    assert tables["memory_sessions"] == 1
    assert tables["memories"] == 0


def test_probes_always_return_rows(client):
    body = client.get("/api/process/probes").json()
    keys = {probe["key"] for probe in body["probes"]}
    assert {"capture", "ocr", "embeddings", "llm", "voice", "database", "storage"} == keys
    assert all(probe["status"] in {"ok", "degraded", "blocked", "unknown"} for probe in body["probes"])


def test_routes_require_a_token():
    app = FastAPI()
    app.include_router(router)
    unauthenticated = TestClient(app, raise_server_exceptions=False)
    for path in ("/api/process/trace", "/api/process/pulse", "/api/process/probes"):
        assert unauthenticated.get(path).status_code in (401, 403)


def test_stream_rejects_a_bad_token(client):
    assert client.get("/api/process/stream?token=not-a-jwt").status_code == 401


def test_step_rejects_an_unknown_stage(client):
    response = client.post("/api/process/step", json={"stage": "teleport"})
    assert response.status_code == 400


def test_events_endpoint_filters_by_pipeline(client, store):
    from app.trace import store as store_module

    store_module.trace_store.clear()
    store_module.trace_store.record("rag", "retrieval", "ok", data={"query": "q1"}, run_id="r1")
    store_module.trace_store.record("screen", "frame_captured", "ok", data={"screenshot_id": 1}, run_id="s1")
    body = client.get("/api/process/events?pipeline=rag").json()
    assert [event["pipeline"] for event in body["events"]] == ["rag"]
    store_module.trace_store.clear()


def test_demo_seed_writes_labelled_rows(client, db, user):
    response = client.post("/api/process/demo-data", json={"count": 2, "topic": "database normal forms"})
    body = response.json()
    assert len(body["seeded"]) == 2
    assert body["trace"]["stage"] == "demo_data"
    rows = db.query(Memory).all()
    assert len(rows) == 2
    assert all(row.source_type == "demo_seed" for row in rows)
    assert all("database normal forms" in row.content for row in rows)


def test_single_step_capture_works_without_a_display(client, db, user):
    """The synthetic frame path must still produce a real Screenshot row."""
    response = client.post("/api/process/step", json={"stage": "frame_captured", "live": False})
    body = response.json()
    assert body["status"] == "ok"
    assert body["next_stage"] == "ocr_text"
    assert body["frame"]["mode"] in {"live", "synthetic"}
    assert body["trace"]["pipeline"] == "screen"
    assert db.query(Screenshot).count() == 1


def test_synthetic_frames_differ_between_sweeps(client, db):
    """Two sweeps must produce distinct frames, or the content-hash dedupe
    correctly turns every subsequent memory stage into a no-op."""
    first = client.post("/api/process/step", json={"stage": "frame_captured", "live": False}).json()
    import time as _time

    _time.sleep(1.1)  # the stamp has one-second resolution
    second = client.post("/api/process/step", json={"stage": "frame_captured", "live": False}).json()
    assert first["trace"]["data"]["image_hash"] != second["trace"]["data"]["image_hash"]


def test_sweep_returns_a_complete_frame(client):
    body = client.post("/api/process/sweep?live=false").json()
    frame = body["frame"]
    assert frame["screenshot_id"]
    assert isinstance(frame["text"], str)
    assert isinstance(frame["chunks"], list)
    assert isinstance(frame["memory_ids"], list)
    # The memory stage must have run; embedding may be blocked when the
    # sentence-transformers package is absent (that is a correct report).
    stages = {step["trace"]["stage"]: step["status"] for step in body["stages"] if step.get("trace")}
    assert stages["frame_captured"] == "ok"
    assert stages["memory"] in {"ok", "skipped"}


def test_live_flag_reaches_the_capture_stage(client, db):
    """The Monitor's 'capture my real screen' toggle sends live=true. The
    capture must still succeed when no display exists (falling back to the
    labelled synthetic frame), and the mode must say which one happened."""
    step = client.post("/api/process/step", json={"stage": "frame_captured", "live": True}).json()
    assert step["status"] == "ok"
    assert step["frame"]["mode"] in {"live", "synthetic"}

    sweep = client.post("/api/process/sweep?live=true").json()
    capture = sweep["stages"][0]
    assert capture["status"] == "ok"
    assert capture["trace"]["data"]["mode"] in {"live", "synthetic"}
    assert sweep["frame"]["screenshot_id"]
