"""The tiny API the pipelines call to record a stage.

Keep this module dependency-light: it is imported by the capture loop, the OCR
worker, the mail agent and the RAG pipeline, none of which should grow an
import cycle through the trace layer.
"""
from __future__ import annotations

from typing import Any

from app.trace.store import trace_store


def trace(
    pipeline: str,
    stage: str,
    status: str = "ok",
    *,
    data: Any = None,
    value: Any = None,
    message: str = "",
    run_id: str = "",
    duration_ms: float | None = None,
    source: str = "",
    error: str = "",
) -> dict | None:
    """Record one pipeline stage. Returns the stored event (None if duplicate).

    FAIL-SAFE BY CONTRACT: this is called from inside the capture loop, the
    OCR worker and the RAG answer path. If the monitor itself breaks (a bug in
    serialisation, a full queue, anything), the pipeline must keep working and
    the user must still get their answer - so failures are logged and
    swallowed here, in exactly one place.
    """
    try:
        return trace_store.record(
            pipeline,
            stage,
            status,
            data=data,
            value=value,
            message=message,
            run_id=run_id,
            duration_ms=duration_ms,
            source=source,
            error=error,
        )
    except Exception as exc:  # pragma: no cover - defensive
        print(f"[Trace] dropped {pipeline}/{stage}: {type(exc).__name__}: {exc}")
        return None


def trace_error(pipeline: str, stage: str, exc: Exception, *, run_id: str = "", source: str = "", data: Any = None) -> dict | None:
    """Convenience wrapper: a failed stage with the exception type in the message."""
    return trace(
        pipeline,
        stage,
        "failed",
        data=data or {},
        message=f"{type(exc).__name__}: {exc}",
        error=str(exc),
        run_id=run_id,
        source=source,
    )
