"""Process Monitor API - what the app is collecting, stage by stage.

    GET  /api/process/trace          pipelines, stage history, latest runs
    GET  /api/process/events         ring buffer (after_id, pipeline, limit)
    GET  /api/process/stream         Server-Sent Events of every new trace event
    GET  /api/process/pulse          live counts from the actual tables
    GET  /api/process/probes         read-only health checks (mss, tesseract, ...)

    POST /api/process/trace/reset    clear the in-memory ring (history rows are kept)
    POST /api/process/step           run ONE screen-pipeline stage, return its event
    POST /api/process/sweep          run the whole screen pipeline once, end to end
    POST /api/process/demo-data      generate raw sample data (not a pipeline run)

Design notes:

*   SSE, not the existing /ws/live, because the monitor is the one page that
    needs a *complete, ordered* stream. WebSocket broadcasts in this codebase
    are advisory (the browser caches 30) and would drop events silently. SSE
    is a plain GET - it survives proxies, reconnects with Last-Event-ID, and
    needs no dependency.
*   Nothing here mutates memory state except the explicit step/sweep calls,
    which write exactly the rows a real capture writes.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import settings
from app.database.session import get_db
from app.models.capture import MemorySession, Screenshot
from app.models.memory import Memory
from app.models.ocr import ExtractedText, OCRMetadata, ProcessedSession, SemanticChunk
from app.models.user import User
from app.trace.event import PIPELINES, STAGE_LABELS
from app.trace.probes import probe_hardware, run_probes
from app.trace.recorder import trace
from app.trace.screen_pipeline import SCREEN_RUN, StepFrame, inspector
from app.trace.store import trace_store
from app.websocket.manager import manager

router = APIRouter(prefix="/api/process", tags=["process"])

# The single-step executor costs a model load on first use; run it in a thread
# so the async event loop (and the SSE streams) stay responsive.
STEP_STAGES = ["frame_captured", "ocr_text", "chunks", "memory", "embedding"]


# --------------------------------------------------------------------- state
@router.get("/trace")
def trace_overview(_user: User = Depends(get_current_user)):
    """Pipeline catalogue + per-stage history + live counters."""
    pipelines = []
    for pipeline in PIPELINES:
        runs = trace_store.runs(pipeline["key"])
        pipelines.append({
            **pipeline,
            "counts": trace_store.counts(pipeline["key"]),
            "latest_run": runs[0] if runs else None,
            "runs": runs[:12],
            "available_stages": [{"key": stage, "label": STAGE_LABELS.get(stage, stage)}
                                 for stage in pipeline["stages"]],
        })

    return {
        "meta": trace_store.meta(),
        "hardware": probe_hardware(),
        "pipelines": pipelines,
        "events": trace_store.snapshot(limit=120),
    }


@router.get("/events")
def trace_events(after_id: int = 0, limit: int = Query(default=200, ge=1, le=1000),
                 pipeline: str = "", _user: User = Depends(get_current_user)):
    rows = trace_store.snapshot(after_id=after_id, limit=limit, pipeline=pipeline)
    return {"events": rows, "last_id": trace_store.last_id()}


@router.get("/stream")
async def trace_stream(request: Request, after_id: int = Query(default=0, ge=0),
                       token: str = ""):
    """SSE feed of trace events. EventSource cannot send Authorization headers,
    so the JWT is passed as a query parameter and validated here."""
    from app.auth.security import decode_token

    header = request.headers.get("authorization", "")
    bearer = header.split(" ", 1)[1] if header.lower().startswith("bearer ") else ""
    if not decode_token(token or bearer):
        raise HTTPException(status_code=401, detail="Invalid token")

    queue = trace_store.subscribe()

    async def event_source():
        try:
            # 1. Replay anything the client missed, then follow live.
            backlog = trace_store.snapshot(after_id=after_id, limit=300)
            heartbeat = 0
            for event in backlog:
                yield f"id: {event['id']}\ndata: {json.dumps(event)}\n\n"
            last_seen = backlog[-1]["id"] if backlog else after_id

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    heartbeat += 1
                    yield f": keep-alive {heartbeat}\n\n"
                    continue
                if event["id"] <= last_seen:
                    continue
                last_seen = event["id"]
                yield f"id: {event['id']}\ndata: {json.dumps(event)}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            trace_store.unsubscribe(queue)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )


# --------------------------------------------------------------------- pulse
@router.get("/pulse")
def pulse(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    """Live numbers read from the real tables - the monitor's ground truth."""
    from app.services.capture_service import capture_manager
    from app.services.ocr_service import ocr_processor
    from app.workers.embedding_worker import embedding_worker

    since = datetime.utcnow() - timedelta(minutes=10)
    now = datetime.utcnow()

    def _count(model, *criteria):
        try:
            query = db.query(func.count(model.id))
            for criterion in criteria:
                query = query.filter(criterion)
            return int(query.scalar() or 0)
        except Exception:
            return 0

    from app.models.semantic import VectorMemory

    tables = {
        "memory_sessions": _count(MemorySession),
        "screenshots": _count(Screenshot),
        "screenshots_10m": _count(Screenshot, Screenshot.captured_at >= since),
        "extracted_text": _count(ExtractedText),
        "semantic_chunks": _count(SemanticChunk),
        "ocr_completed": _count(OCRMetadata, OCRMetadata.status == "completed"),
        "ocr_failed": _count(OCRMetadata, OCRMetadata.status == "failed"),
        "processed_sessions": _count(ProcessedSession),
        "memories": _count(Memory),
        "memories_10m": _count(Memory, Memory.created_at >= since),
        "vector_memory": _count(VectorMemory),
    }
    try:
        latest_memory = (db.query(Memory).order_by(Memory.created_at.desc()).first())
        latest = {"memory_id": latest_memory.id, "title": latest_memory.title,
                  "at": latest_memory.created_at.isoformat() if latest_memory.created_at else None}
    except Exception:
        latest = None

    return {
        "at": now.isoformat(),
        "tables": tables,
        "latest_memory": latest,
        "services": {
            "capture": capture_manager.status(),
            "ocr": ocr_processor.status(),
            "embedding": embedding_worker.status(),
        },
        "trace": trace_store.meta(),
        "live_socket_clients": len(getattr(manager, "active_connections", [])),
    }


# -------------------------------------------------------------------- probes
@router.get("/probes")
def probes(keys: str = "", _user: User = Depends(get_current_user)):
    selected = [key.strip() for key in keys.split(",") if key.strip()] or None
    return {"hardware": probe_hardware(), "probes": run_probes(selected),
            "at": datetime.utcnow().isoformat()}


# -------------------------------------------------------------- reset / run
@router.post("/trace/reset")
def reset_trace(pipeline: str = "", _user: User = Depends(get_current_user)):
    if pipeline:
        trace_store.reset_run(pipeline)
        return {"reset": pipeline, "meta": trace_store.meta()}
    trace_store.clear()
    trace("system", "trace_cleared", "ok", message="Trace ring cleared by operator",
          run_id="system:monitor", source="process-monitor")
    return {"reset": "all", "meta": trace_store.meta()}


class StepRequest(BaseModel):
    stage: str = "frame_captured"
    frame: dict | None = None
    live: bool = False          # capture the real desktop when possible
    user_id: int | None = None


@router.post("/step")
async def run_step(payload: StepRequest, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    """Execute one screen-pipeline stage and return its trace event verbatim."""
    from app.services.ocr_service import ocr_processor

    stage = payload.stage
    if stage not in STEP_STAGES:
        raise HTTPException(status_code=400,
                            detail=f"stage must be one of {STEP_STAGES}")

    def work():
        # The OCR worker is bound to the server's event loop; replaying an
        # embed job enqueues onto that same queue from this worker thread.
        ocr_processor.is_running = True
        if stage == "frame_captured":
            return inspector.capture_frame(db, user.id, payload.live, source="process-monitor")

        frame = inspector.frame_for_step(db, payload.frame, allow_new=True,
                                         user_id=user.id, source="process-monitor")
        if isinstance(frame, str):
            return {"status": "skipped", "message": frame, "trace": None}
        if stage == "ocr_text":
            return inspector.extract_text(db, frame)
        if stage == "chunks":
            return inspector.chunk_text(frame)
        if stage == "memory":
            return inspector.write_memory(db, frame)
        if stage == "embedding":
            return inspector.embed_memory(db, frame)
        return {"status": "skipped", "message": "unknown stage", "trace": None}

    result = await asyncio.to_thread(work)
    result["next_stage"] = (
        STEP_STAGES[STEP_STAGES.index(stage) + 1]
        if stage in STEP_STAGES and STEP_STAGES.index(stage) + 1 < len(STEP_STAGES)
        else None
    )
    return result


@router.post("/sweep")
async def run_sweep(live: bool = Query(default=False), db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    """Run the complete screen pipeline once, in order, and report every stage.

    This is the "watch the whole process" button: capture -> OCR -> chunk ->
    memory -> embedding, each stage recorded with its own event and timing.
    """
    from app.services.ocr_service import ocr_processor

    def work():
        results = []
        ocr_processor.is_running = True
        capture = inspector.capture_frame(db, user.id, live, source="process-monitor")
        results.append(capture)
        if capture.get("status") != "ok":
            return results

        frame = StepFrame(screenshot_id=capture["frame"]["screenshot_id"],
                          file_path=capture["frame"].get("file_path", ""), run_id=SCREEN_RUN)
        text = inspector.extract_text(db, frame)
        results.append(text)
        results.append(inspector.chunk_text(frame))
        results.append(inspector.write_memory(db, frame))
        results.append(inspector.embed_memory(db, frame))
        return results

    results = await asyncio.to_thread(work)
    statuses = [step.get("status") for step in results]
    # Each step returns the frame it carried; the last one is the complete
    # record (OCR text, chunk list, memory ids), which is what the UI keeps.
    frame = None
    for step in results:
        if step.get("frame"):
            frame = step["frame"]
    return {
        "status": "ok" if all(status in ("ok", "skipped") for status in statuses) else "attention",
        "stages": results,
        "frame": frame,
        "hardware": probe_hardware(),
    }


# ------------------------------------------------------------------- demo
def _demo_lines(index: int) -> list[str]:
    """Rotating study-note content so repeated clicks create distinct memories."""
    blocks = [
        ["Third Normal Form (3NF): every non-prime attribute depends on the key,",
         "the whole key, and nothing but the key.",
         "BCNF removes remaining non-trivial dependencies whose left side is",
         "not a superkey, so update anomalies disappear at the cost of joins."],
        ["Spaced repetition schedules a review just before predicted forgetting;",
         "the interval multiplies after each successful recall.",
         "Retrieval practice beats re-reading because recall is effortful and",
         "strengthens the path that future recall will follow."],
        ["Adaptive memory scoring combines relevance, frequency, recency,",
         "connectivity, confirmation, future utility, redundancy and contradiction.",
         "Recency decays exponentially with a 45-day half-life, so stale notes sink",
         "below fresh evidence while still remaining retrievable."],
        ["Contradiction-aware retrieval detects when two memories disagree about",
         "the same subject, for example two different exam dates.",
         "The newer fact supersedes the older one and the conflict is recorded so",
         "an answer can cite the resolved value instead of guessing."],
        ["Memory consolidation merges near-duplicate notes: if the cosine",
         "similarity of two memories passes the threshold they collapse into one,",
         "and the survivor inherits the higher adaptive score.",
         "This keeps the store small without losing the evidence trail."],
    ]
    return blocks[index % len(blocks)]


class DemoRequest(BaseModel):
    count: int = 3
    topic: str = "study notes"


@router.post("/demo-data")
def demo_data(payload: DemoRequest, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    """Insert raw sample memories into the real tables.

    Explicitly *not* a pipeline run: the response says so and the UI labels it
    "raw seed". It exists so a reviewer can see rows appear in Knowledge and
    the Memory Lab before any screen capture has happened on the machine.
    """
    import hashlib
    import random

    from app.memory.archive import memory_archive

    count = max(1, min(int(payload.count or 1), 10))
    session = MemorySession(user_id=user.id, session_type="demo_seed", is_active=False)
    db.add(session)
    db.commit()
    db.refresh(session)

    created: list[dict] = []
    start = random.randint(0, 4)
    for offset in range(count):
        lines = _demo_lines(start + offset)
        content = f"{payload.topic}: " + " ".join(lines)
        digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
        memory = Memory(
            session_id=session.id,
            title=f"{payload.topic.title()} (seed {offset + 1})"[:220],
            content=content,
            content_hash=digest,
            source_type="demo_seed",
            app_source="process-monitor",
            topic_label=payload.topic[:160] or "General",
            category="learning",
        )
        db.add(memory)
        db.commit()
        db.refresh(memory)
        created.append({"memory_id": memory.id, "title": memory.title,
                        "chars": len(content)})

    memory_archive.rebuild_session(db, session.id)

    event = trace(
        "system", "demo_data", "ok",
        message=f"{len(created)} raw sample memory row(s) seeded into session #{session.id} "
                "(data seed, not a pipeline run)",
        run_id="system:monitor", source="process-monitor",
        data={"session_id": session.id, "memory_ids": [row["memory_id"] for row in created],
              "counts": len(created), "kind": "seed"},
    )
    return {"seeded": created, "session_id": session.id, "trace": event}


@router.get("/config")
def monitor_config(_user: User = Depends(get_current_user)):
    """Environment facts the monitor needs to label data honestly."""
    return {
        "app_env": settings.app_env,
        "database": settings.database_url,
        "chat_model": settings.openai_model,
        "mail_sync": {"enabled": settings.mail_sync_enabled,
                      "interval_minutes": settings.mail_sync_interval_minutes},
        "wake_word": settings.wake_word_model,
        "screen_run": SCREEN_RUN,
    }
