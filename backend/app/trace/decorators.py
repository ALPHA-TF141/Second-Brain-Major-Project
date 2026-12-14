"""Decorator that makes a research component visible on the Process Monitor.

The research endpoints are plain FastAPI functions whose return values are the
component's real result. Rather than spray trace() calls through each body,
this wrapper times the invocation and records a compact summary of whatever it
returned - including failures, which previously only reached stderr.

``functools.wraps`` is essential: FastAPI reads the endpoint signature to wire
``Depends(get_db)`` and query parameters. Without it the wrapper would appear
to take ``*args, **kwargs`` and dependency injection would break.
"""
from __future__ import annotations

import asyncio
import functools
import time
from typing import Any, Callable

from app.trace.recorder import trace, trace_error

PIPELINE = "research"


def _summary(value: Any) -> dict:
    """A few honest numbers from a component result, never the whole payload."""
    if not isinstance(value, dict):
        if isinstance(value, (list, tuple)):
            return {"items": len(value)}
        return {}
    summary: dict[str, Any] = {}
    for key, item in value.items():
        if len(summary) >= 8:
            break
        if isinstance(item, bool) or isinstance(item, (int, float)):
            summary[key] = item
        elif isinstance(item, (list, tuple)):
            summary[f"{key}_count"] = len(item)
    return summary


def traced_research(component: str, label: str) -> Callable:
    def decorator(func: Callable) -> Callable:
        run_id = f"research:{component}"

        def _record(status: str, started: float, result=None, exc: Exception | None = None):
            if exc is not None:
                trace_error(PIPELINE, "result", exc, run_id=run_id,
                            source="research-route",
                            data={"component": component, "label": label})
                return
            trace(
                PIPELINE, "result", status,
                message=f"{label} -> {status}",
                run_id=run_id, source="research-route",
                duration_ms=(time.perf_counter() - started) * 1000,
                data={"component": component, "label": label, "summary": _summary(result)},
            )

        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                started = time.perf_counter()
                trace(PIPELINE, "run", "running", message=f"{label} started",
                      run_id=run_id, source="research-route",
                      data={"component": component, "label": label})
                try:
                    result = await func(*args, **kwargs)
                except Exception as exc:
                    _record("failed", started, exc=exc)
                    raise
                _record("ok", started, result)
                return result

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args, **kwargs):
            started = time.perf_counter()
            trace(PIPELINE, "run", "running", message=f"{label} started",
                  run_id=run_id, source="research-route",
                  data={"component": component, "label": label})
            try:
                result = func(*args, **kwargs)
            except Exception as exc:
                _record("failed", started, exc=exc)
                raise
            _record("ok", started, result)
            return result

        return sync_wrapper

    return decorator
