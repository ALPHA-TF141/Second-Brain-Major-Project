"""Inspect the capture pipeline one stage at a time.

This is the module behind the Process Monitor's "single step" control. It is
deliberately NOT a simulation: each step calls the same service object the
real pipeline uses (ScreenshotService, OCREngine, SemanticChunker, the memory
archive, embedding_model + chroma_store) and records what that call actually
returned with ``trace(...)``.

Why a separate runner instead of a debugger or log scraping:

*   The real capture loop is an asyncio task inside the server. A user cannot
    pause it mid-frame from the UI, and one tick silently does five sub-steps.
*   Stepping from a request handler gives each sub-step its own request, its
    own trace event and its own timing, while still writing into the SAME
    database tables the background loop writes - so "single step" produces
    real memories you can find in Knowledge, not fake ones.

Each step's return value is ``{"status", "message", "trace", ...data}``. The
UI shows it verbatim; nothing here decides presentation.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha1
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.models.capture import MemorySession, Screenshot
from app.models.memory import Memory
from app.trace.recorder import trace, trace_error

PIPELINE = "screen"

# The one-run identity used by the single-step executor and the capture manager
# when "start traced capture" is requested, so both feed the same run row.
SCREEN_RUN = "screen:sweep"


@dataclass
class StepFrame:
    """What the executor carries between steps (frame -> text -> chunks -> ...)."""

    screenshot_id: int
    file_path: str
    run_id: str = SCREEN_RUN
    text: str = ""
    language: str = ""
    engine: str = ""
    chunks: list[dict] = field(default_factory=list)
    memory_ids: list[int] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "screenshot_id": self.screenshot_id,
            "file_path": self.file_path,
            "text": self.text[:4000],
            "language": self.language,
            "engine": self.engine,
            "chunks": self.chunks,
            "memory_ids": self.memory_ids,
            **self.extra,
        }


class ScreenPipelineInspector:
    # ------------------------------------------------------------ session
    def ensure_session(self, db: Session, user_id: int) -> MemorySession:
        """Reuse the live capture session, or open an inspection session."""
        from app.services.capture_service import capture_manager

        if capture_manager.session_id:
            session = db.query(MemorySession).filter(MemorySession.id == capture_manager.session_id).first()
            if session:
                return session

        session = MemorySession(user_id=user_id, session_type="inspection", is_active=False)
        db.add(session)
        db.commit()
        db.refresh(session)
        return session

    # -------------------------------------------------------------- frame
    def capture_frame(self, db: Session, user_id: int, force_live: bool, *, source: str = "process-monitor") -> dict:
        """Grab one screen frame and store it as a Screenshot row.

        ``force_live=True`` captures the real desktop now (mss). When the frame
        cannot be read (headless host, missing permission, no display) the
        fallback is a rendered synthetic screen that travels the SAME storage
        and OCR path, and the trace event says ``synthetic`` - the demo can
        never be mistaken for a real capture.
        """
        from app.capture.screenshot_service import ScreenshotService

        session = self.ensure_session(db, user_id)
        service = ScreenshotService()
        started = time.perf_counter()

        live_error = ""
        result = None
        mode = "live"
        if force_live:
            try:
                result = service.capture(session.id)
            except Exception as exc:  # ImportError, no display, permission...
                live_error = f"{type(exc).__name__}: {exc}"

        if not result:
            mode = "synthetic"
            result = self._synthetic_frame(service, session.id)

        if not result:
            event = trace(
                PIPELINE, "frame_captured", "failed",
                message="Frame could not be stored" + (f" (live: {live_error})" if live_error else ""),
                run_id=SCREEN_RUN, source=source,
                data={"session_id": session.id, "mode": mode},
            )
            return {"status": "failed", "message": event["message"] if event else "capture failed",
                    "trace": event, "session_id": session.id}

        screenshot = Screenshot(session_id=session.id, **result)
        db.add(screenshot)
        db.commit()
        db.refresh(screenshot)

        duration_ms = (time.perf_counter() - started) * 1000
        event = trace(
            PIPELINE, "frame_captured", "ok",
            message=f"{mode} frame {result['width']}x{result['height']} stored",
            run_id=SCREEN_RUN, source=source, duration_ms=duration_ms,
            data={
                "screenshot_id": screenshot.id,
                "session_id": session.id,
                "mode": mode,
                "live_error": live_error[:300],
                "width": result["width"],
                "height": result["height"],
                "image_hash": result["image_hash"][:16],
                "bytes": Path(result["file_path"]).stat().st_size if Path(result["file_path"]).exists() else None,
                "file": Path(result["file_path"]).name,
            },
            value=mode,
        )
        step_frame = StepFrame(screenshot_id=screenshot.id, file_path=result["file_path"],
                               run_id=SCREEN_RUN)
        return {
            "status": "ok",
            "message": event["message"] if event else "frame stored",
            "trace": event,
            "frame": {**step_frame.to_dict(),
                      "session_id": session.id, "mode": mode,
                      "width": result["width"], "height": result["height"]},
        }

    def _synthetic_frame(self, service, session_id: int) -> dict | None:
        """Render a deterministic study screen, run it through the real encoder."""
        try:
            import cv2
            import numpy as np
        except Exception:
            return None
        try:
            width, height = 1280, 720
            frame = np.full((height, width, 3), 247, dtype=np.uint8)
            frame[:64, :] = (32, 33, 36)          # title bar (BGR)
            cv2.putText(frame, "Study session - Normalization (DBMS) - Chrome", (18, 42),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (235, 235, 235), 2, cv2.LINE_AA)
            lines = [
                "Third Normal Form (3NF): a relation is in 3NF if it is in 2NF and no",
                "non-prime attribute is transitively dependent on the primary key.",
                "Boyce-Codd Normal Form (BCNF) removes non-trivial functional",
                "dependencies whose left side is not a superkey.",
                "Normalization reduces redundancy and update anomalies; excessive",
                "decomposition hurts read speed because it needs more joins.",
                "Query plans: the optimizer estimates selectivity before choosing",
                "between an index scan and a sequential scan.",
                "Memory consolidation merges near-duplicate notes about normalization;",
                "contradiction-aware retrieval surfaces the newer BCNF example.",
            ]
            # Date the screen so successive sweeps produce distinct content
            # instead of an identical frame whose memories content-hash dedupe
            # (which is correct behaviour, but makes the demo inert).
            stamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            cv2.putText(frame, f"Captured {stamp}", (40, 676),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.62, (110, 110, 110), 1, cv2.LINE_AA)
            for index, line in enumerate(lines):
                cv2.putText(frame, line, (40, 130 + index * 52),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.78, (25, 25, 25), 2, cv2.LINE_AA)
            ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
            if not ok:
                return None
            image_bytes = encoded.tobytes()

            session_dir = service.storage_root / str(session_id)
            session_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_synthetic.jpg"
            file_path = session_dir / filename
            file_path.write_bytes(image_bytes)
            # keep the live preview coherent for the Monitor's stream tile
            try:
                (service.storage_root / "live_preview.jpg").write_bytes(image_bytes)
            except Exception:
                pass
            return {
                "file_path": str(file_path),
                "image_hash": sha1(image_bytes).hexdigest(),
                "width": width,
                "height": height,
            }
        except Exception:
            return None

    # ----------------------------------------------------------- OCR text
    def extract_text(self, db: Session, frame: StepFrame, *, source: str = "process-monitor") -> dict:
        screenshot = db.query(Screenshot).filter(Screenshot.id == frame.screenshot_id).first()
        if not screenshot:
            return self._missing("ocr_text", "Screenshot row not found", frame, source)

        started = time.perf_counter()
        try:
            from app.extraction.text_cleaner import TextCleaner
            from app.metadata.metadata_extractor import MetadataExtractor
            from app.ocr.ocr_engine import OCREngine
            from app.preprocessing.image_preprocessor import ImagePreprocessor

            prepared = ImagePreprocessor().prepare_for_ocr(screenshot.file_path)
            result = OCREngine().extract_text(prepared, language="eng+tam", original_path=screenshot.file_path)
            clean_text = TextCleaner().clean(result["text"])
            quality = MetadataExtractor().quality_score(clean_text)
        except Exception as exc:
            event = trace_error(PIPELINE, "ocr_text", exc, run_id=frame.run_id, source=source,
                                data={"screenshot_id": screenshot.id})
            return {"status": "failed", "message": event["message"] if event else str(exc),
                    "trace": event, "frame": frame.to_dict()}

        frame.text, frame.language, frame.engine = clean_text, result["language"], result["engine"]
        frame.extra.update({"raw_chars": len(result["text"] or ""), "clean_chars": len(clean_text),
                            "quality": quality, "prepared_shape": list(getattr(prepared, "shape", []))})
        duration_ms = (time.perf_counter() - started) * 1000
        status = "ok" if clean_text.strip() else "skipped"
        event = trace(
            PIPELINE, "ocr_text", status,
            message=(f"{result['engine']} returned {len(clean_text)} clean chars"
                     if clean_text.strip() else "No text found in this frame"),
            run_id=frame.run_id, source=source, duration_ms=duration_ms,
            data={"screenshot_id": screenshot.id, "engine": result["engine"],
                  "language": result["language"], **frame.extra},
            value=clean_text[:600],
        )
        return {"status": status, "message": event["message"] if event else "",
                "trace": event, "text": clean_text, "frame": frame.to_dict()}

    # ------------------------------------------------------------- chunks
    def chunk_text(self, frame: StepFrame, *, source: str = "process-monitor") -> dict:
        started = time.perf_counter()
        try:
            from app.chunking.semantic_chunker import SemanticChunker

            chunks = SemanticChunker().chunk(frame.text)
        except Exception as exc:
            event = trace_error(PIPELINE, "chunks", exc, run_id=frame.run_id, source=source,
                                data={"screenshot_id": frame.screenshot_id})
            return {"status": "failed", "message": event["message"] if event else str(exc),
                    "trace": event, "frame": frame.to_dict()}

        frame.chunks = chunks
        duration_ms = (time.perf_counter() - started) * 1000
        status = "ok" if chunks else "skipped"
        topics = sorted({chunk.get("topic_label", "") for chunk in chunks if chunk.get("topic_label")})
        preview = [{"topic": chunk.get("topic_label"),
                    "chars": len(chunk.get("content") or ""),
                    "content": (chunk.get("content") or "")[:220]} for chunk in chunks[:6]]
        event = trace(
            PIPELINE, "chunks", status,
            message=(f"{len(chunks)} chunk(s) across {len(topics)} topic(s)"
                     if chunks else "Nothing to chunk (empty OCR text)"),
            run_id=frame.run_id, source=source, duration_ms=duration_ms,
            data={"screenshot_id": frame.screenshot_id, "counts": len(chunks),
                  "topics": topics[:8], "preview": preview},
            value=preview,
        )
        return {"status": status, "message": event["message"] if event else "",
                "trace": event, "chunks": chunks, "frame": frame.to_dict()}

    # ------------------------------------------------------------- memory
    def write_memory(self, db: Session, frame: StepFrame, *, source: str = "process-monitor") -> dict:
        """Persist chunks as memories by running the real archive builder.

        The OCR worker stores ExtractedText + SemanticChunks and then calls
        ``memory_archive.rebuild_session``. This step replays exactly that data
        path (chunks -> memories -> tags -> search index -> session summary)
        inside one transaction so the monitor can show the rows that appeared.
        """
        screenshot = db.query(Screenshot).filter(Screenshot.id == frame.screenshot_id).first()
        if not screenshot or not frame.chunks:
            return self._missing("memory", "No screenshot/chunks to store", frame, source)

        started = time.perf_counter()
        try:
            from app.models.ocr import ExtractedText, SemanticChunk
            from app.services.capture_service import capture_manager

            existing = db.query(ExtractedText).filter(ExtractedText.screenshot_id == screenshot.id).first()
            if not existing:
                existing = ExtractedText(
                    screenshot_id=screenshot.id, session_id=screenshot.session_id,
                    app_source="unknown", source_type="screen",
                    raw_text=frame.text, clean_text=frame.text,
                    language=frame.language or "eng+tam",
                )
                db.add(existing)
                db.flush()

            for chunk in frame.chunks:
                db.add(SemanticChunk(
                    extracted_text_id=existing.id, screenshot_id=screenshot.id,
                    session_id=screenshot.session_id,
                    content=chunk.get("content", ""),
                    topic_label=chunk.get("topic_label", "General"),
                    source_type=chunk.get("source_type", "screen"),
                    app_source="unknown",
                ))
            from app.models.ocr import OCRMetadata
            if not db.query(OCRMetadata).filter(OCRMetadata.screenshot_id == screenshot.id).first():
                db.add(OCRMetadata(
                    screenshot_id=screenshot.id, session_id=screenshot.session_id,
                    engine=frame.engine or "unknown", status="completed",
                    language=frame.language or "eng+tam",
                    quality_score=int(frame.extra.get("quality") or 0),
                ))
            db.commit()

            # Same side effects the background loop performs on a real capture.
            from app.services.ocr_service import ocr_processor
            ocr_processor._refresh_processed_session(db, screenshot.session_id)
            db.commit()
            from app.memory.archive import memory_archive
            memory_archive.rebuild_session(db, screenshot.session_id)
            capture_manager.screenshot_count += 1
        except Exception as exc:
            db.rollback()
            event = trace_error(PIPELINE, "memory", exc, run_id=frame.run_id, source=source,
                                data={"screenshot_id": screenshot.id})
            return {"status": "failed", "message": event["message"] if event else str(exc),
                    "trace": event, "frame": frame.to_dict()}

        chunk_ids = [row.id for row in db.query(SemanticChunk.id)
                     .filter(SemanticChunk.screenshot_id == screenshot.id).all()]
        memories = (db.query(Memory)
                    .filter(Memory.screenshot_id == screenshot.id)
                    .order_by(Memory.id.asc()).all())
        frame.memory_ids = [memory.id for memory in memories]
        duration_ms = (time.perf_counter() - started) * 1000
        preview = [{"id": memory.id, "title": memory.title, "topic": memory.topic_label,
                    "chars": len(memory.content or ""), "content": (memory.content or "")[:220]}
                   for memory in memories[:6]]
        event = trace(
            PIPELINE, "memory", "ok" if memories else "skipped",
            message=(f"{len(memories)} memory row(s) written (chunks {chunk_ids})"
                     if memories else
                     f"{len(chunk_ids)} chunk(s) matched content already in memory - "
                     "nothing duplicated this cycle"),
            run_id=frame.run_id, source=source, duration_ms=duration_ms,
            data={"screenshot_id": screenshot.id, "counts": len(memories),
                  "semantic_chunk_ids": chunk_ids, "memory_ids": frame.memory_ids,
                  "preview": preview},
            value=preview,
        )
        return {"status": "ok" if memories else "skipped", "message": event["message"] if event else "",
                "trace": event, "memories": preview, "frame": frame.to_dict()}

    # ---------------------------------------------------------- embedding
    def embed_memory(self, db: Session, frame: StepFrame, *, source: str = "process-monitor") -> dict:
        """Index the newest memory for this frame through the embedding worker.

        Uses the worker's own ``_index_memory`` so the trace reflects the real
        model/chroma behaviour - including unavailability, which is reported as
        a blocked stage with the install hint, never as a success.
        """
        from app.workers.embedding_worker import embedding_worker

        if not frame.memory_ids:
            frame.memory_ids = [row.id for row in db.query(Memory.id)
                                .filter(Memory.screenshot_id == frame.screenshot_id).all()]
        if not frame.memory_ids:
            return self._missing("embedding", "No memory to embed", frame, source)

        memory_id = frame.memory_ids[-1]
        started = time.perf_counter()
        try:
            embedding_worker._index_memory(memory_id)
            status, message, error = "ok", f"memory #{memory_id} embedded and upserted into the vector store", ""
        except Exception as exc:
            status = "blocked" if "unavailable" in str(exc).lower() else "failed"
            message = f"memory #{memory_id}: {type(exc).__name__}: {exc}"
            error = str(exc)

        duration_ms = (time.perf_counter() - started) * 1000
        event = trace(
            PIPELINE, "embedding", status,
            message=message, error=error, run_id=frame.run_id, source=source,
            duration_ms=duration_ms,
            data={"memory_id": memory_id,
                  "model": getattr(embedding_worker, "status", lambda: {})().get("embedding_model_ready"),
                  **embedding_worker.status()},
            value=f"memory #{memory_id}",
        )
        return {"status": status, "message": message,
                "trace": event, "frame": frame.to_dict(),
                "worker": embedding_worker.status()}

    # -------------------------------------------------------------- helper
    def _missing(self, stage: str, message: str, frame: StepFrame, source: str) -> dict:
        event = trace(PIPELINE, stage, "skipped", message=message,
                      run_id=frame.run_id, source=source,
                      data={"screenshot_id": frame.screenshot_id})
        return {"status": "skipped", "message": message, "trace": event,
                "frame": frame.to_dict()}

    # --------------------------------------------------------------- frame
    def frame_for_step(self, db: Session, frame_payload: dict | None, *, allow_new: bool = True,
                       user_id: int | None = None, source: str = "process-monitor") -> StepFrame | str:
        """Rebuild the carried frame from the previous step's JSON payload.

        The UI round-trips the returned ``frame`` object between steps, so the
        backend keeps no hidden per-user state. If none is supplied and a
        capture is allowed, a fresh frame is taken so a single click always
        works.
        """
        if frame_payload and frame_payload.get("screenshot_id"):
            return StepFrame(
                screenshot_id=int(frame_payload["screenshot_id"]),
                file_path=str(frame_payload.get("file_path") or ""),
                run_id=frame_payload.get("run_id") or SCREEN_RUN,
                text=frame_payload.get("text") or "",
                language=frame_payload.get("language") or "",
                engine=frame_payload.get("engine") or "",
                chunks=frame_payload.get("chunks") or [],
                memory_ids=frame_payload.get("memory_ids") or [],
                extra=frame_payload.get("extra") or {},
            )
        if not allow_new or user_id is None:
            return "No frame yet: capture a frame first."
        result = self.capture_frame(db, user_id, False, source=source)
        if result.get("status") == "failed":
            return result.get("message") or "capture failed"
        frame = result["frame"]
        return StepFrame(screenshot_id=frame["screenshot_id"], file_path=frame["file_path"])


inspector = ScreenPipelineInspector()
