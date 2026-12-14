"""Bounded in-memory trace store + subscriber fan-out for live streaming.

Design constraints that shaped this file:

*   The tracer is called from async request handlers AND from worker threads
    (screenshot capture, OCR, mail agent). Everything here is therefore
    thread-safe and never awaits: recording an event does the minimum work
    (timestamp, counters, fan-out) and returns.

*   Subscribers are asyncio queues fed with ``put_nowait``. A slow HTTP client
    (SSE) must never block a capture loop, so a full queue drops its oldest
    item instead of applying back-pressure.

*   Memory is bounded. The build runs for hours; the ring keeps the newest
    ``MAX_EVENTS`` entries and the per-run stage history is capped too.
"""
from __future__ import annotations

import asyncio
import threading
from collections import deque
from datetime import datetime
from typing import Any, Iterator

from app.trace.clock import clock
from app.trace.event import PIPELINES, STATUSES, stage_label

MAX_EVENTS = 4000
MAX_RUNS_PER_PIPELINE = 40
MAX_VALUE_CHARS = 700
SUBSCRIBER_QUEUE = 600

OK = "ok"
RUNNING = "running"
FAILED = "failed"
SKIPPED = "skipped"
BLOCKED = "blocked"
IDLE = "idle"
WAITING = "waiting"


def _json_safe(value: Any, depth: int = 0) -> Any:
    """Coerce arbitrary pipeline values into bounded, JSON-serialisable data."""
    if depth > 4:
        return "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return value if len(value) <= MAX_VALUE_CHARS else value[:MAX_VALUE_CHARS] + f"… (+{len(value) - MAX_VALUE_CHARS} chars)"
    if isinstance(value, dict):
        return {str(key): _json_safe(item, depth + 1) for key, item in list(value.items())[:30]}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item, depth + 1) for item in list(value)[:30]]
    return str(value)[:MAX_VALUE_CHARS]


def _dedupe_key(stage: str, data: dict) -> str:
    """One event per distinct artefact of a stage.

    Capture retries the same frame, OCR requeues it, and the RAG loop queries
    every few seconds. The live view must not drown in identical rows, so the
    ring dedupes on the stage's real identity (screenshot id, memory id,
    chunk counts, query text) rather than broadcasting a repeat.
    """
    parts = [stage]
    for key in ("screenshot_id", "memory_id", "session_id", "text", "query", "url", "counts"):
        if key in data and data[key] not in (None, "", {}, []):
            parts.append(f"{key}={data[key]}")
    return "|".join(parts)[:400]


class TraceStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._seq = 0
        self._events: deque[dict] = deque(maxlen=MAX_EVENTS)
        self._known_keys: deque[str] = deque(maxlen=MAX_EVENTS)
        self._known: set[str] = set()
        self._counts: dict[str, dict[str, int]] = {
            pipeline["key"]: {} for pipeline in PIPELINES
        }
        self._last: dict[str, dict] = {}
        # pipeline -> run_id -> {"started_at", "started_offset", "source", "stages": {}}
        self._runs: dict[str, dict[str, dict]] = {pipeline["key"]: {} for pipeline in PIPELINES}
        self._runs_reset: dict[str, dict] = {}
        self._subscribers: set[asyncio.Queue] = set()

    # ------------------------------------------------------------- recording
    def record(
        self,
        pipeline: str,
        stage: str,
        status: str,
        *,
        data: Any = None,
        value: Any = None,
        message: str = "",
        run_id: str = "",
        duration_ms: float | None = None,
        source: str = "",
        error: str = "",
    ) -> dict | None:
        payload = _json_safe(data or {})
        run_id = str(run_id or f"{pipeline}:current")
        source = source or "pipeline"

        with self._lock:
            key = _dedupe_key(stage, payload)
            # Seed rows and clears are deliberate operator actions: every call
            # must be visible even when the payload repeats the previous one.
            always_visible = pipeline == "system" or stage.startswith("run_")
            duplicate = (not always_visible) and key in self._known and status not in (FAILED, BLOCKED)
            if duplicate:
                return None

            self._seq += 1
            event = {
                "id": self._seq,
                "at": clock.now(),
                "wall": datetime.utcnow().isoformat(),
                "pipeline": pipeline,
                "stage": stage,
                "label": stage_label(stage),
                "status": status if status in STATUSES else "ok",
                "run_id": run_id,
                "source": source,
                "message": message,
                "data": payload,
                "value": _json_safe(value),
                "duration_ms": round(float(duration_ms), 1) if duration_ms is not None else None,
                "error": error,
            }
            if key not in self._known:
                self._known_keys.append(key)
                self._known.add(key)
            elif self._known_keys.maxlen and len(self._known_keys) == self._known_keys.maxlen:
                # The deque just evicted its oldest key; keep the set in sync.
                self._known.discard(self._known_keys[0])

            self._events.append(event)
            self._counts.setdefault(pipeline, {})
            self._counts[pipeline][status] = self._counts[pipeline].get(status, 0) + 1
            self._last[pipeline] = event

            runs = self._runs.setdefault(pipeline, {})
            run = runs.get(run_id)
            if run is None:
                run = {
                    "run_id": run_id,
                    "source": source,
                    "started_at": event["wall"],
                    "started_offset": event["at"],
                    "stages": {},
                }
                runs[run_id] = run
                # Oldest insertions fall out first. Python dicts keep insertion
                # order, and started_offset can tie for runs opened in the same
                # millisecond, so insertion order is the reliable key.
                while len(runs) > MAX_RUNS_PER_PIPELINE:
                    runs.pop(next(iter(runs)))

            run["stages"][stage] = {
                "status": event["status"],
                "at": event["at"],
                "wall": event["wall"],
                "value": event["value"],
                "message": message,
                "duration_ms": event["duration_ms"],
                "error": error,
                "id": event["id"],
            }
            run["finished_at"] = event["wall"]
            run["finished_offset"] = event["at"]

            subscribers = list(self._subscribers)

        for queue in subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()          # drop the oldest, keep the newest
                    queue.put_nowait(event)
                except Exception:
                    pass
            except Exception:
                pass

        return event

    # -------------------------------------------------------------- history
    def runs(self, pipeline: str) -> list[dict]:
        """Runs, newest first.

        Insertion order is the tie-breaker: offsets have millisecond
        resolution and two runs opened in the same tick would otherwise sort
        arbitrarily. ``reversed`` returns the last inserted run first.
        """
        with self._lock:
            rows = list(self._runs.get(pipeline, {}).values())[-MAX_RUNS_PER_PIPELINE:]
        return sorted(reversed(rows), key=lambda run: run["started_offset"], reverse=True)

    def latest_run(self, pipeline: str) -> dict | None:
        rows = self.runs(pipeline)
        return rows[0] if rows else None

    def counts(self, pipeline: str) -> dict[str, int]:
        with self._lock:
            return dict(self._counts.get(pipeline, {}))

    def reset_run(self, pipeline: str, run_id: str = "") -> None:
        """Clear a pipeline's stage history so the next sweep starts clean.

        With no run_id the whole pipeline is cleared: stages are shown per
        pipeline, and a selective delete of a guessed default id would leave
        stale tiles behind.
        """
        with self._lock:
            if run_id:
                self._runs.setdefault(pipeline, {}).pop(str(run_id), None)
            else:
                self._runs[pipeline] = {}
            self._runs_reset[pipeline] = {"at": clock.now(), "run_id": run_id or "all"}
            self._counts[pipeline] = {}

    # ---------------------------------------------------------------- events
    def snapshot(self, after_id: int = 0, limit: int = 300, pipeline: str = "") -> list[dict]:
        with self._lock:
            rows = [event for event in self._events if event["id"] > after_id]
        if pipeline:
            rows = [event for event in rows if event["pipeline"] == pipeline]
        return rows[-limit:]

    def last_id(self) -> int:
        with self._lock:
            return self._seq

    # ----------------------------------------------------------- subscribers
    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE)
        with self._lock:
            self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(queue)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    # ------------------------------------------------------------------- meta
    def meta(self) -> dict:
        with self._lock:
            return {
                "clock": clock.snapshot(),
                "event_count": self._seq,
                "buffered_events": len(self._events),
                "max_events": MAX_EVENTS,
                "subscribers": len(self._subscribers),
                "runs_reset": dict(self._runs_reset),
                "last_event_id": self._seq,
            }

    def metrics(self) -> dict:
        """Aggregate counters for the dashboard header (CARD 1)."""
        with self._lock:
            per_pipeline = {
                pipeline: {
                    "counts": dict(self._counts.get(pipeline, {})),
                    "last": self._last.get(pipeline),
                    "runs": len(self._runs.get(pipeline, {})),
                }
                for pipeline in self._runs
            }
        return {**self.meta(), "pipelines": per_pipeline}

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._known_keys.clear()
            self._known.clear()
            self._counts = {pipeline["key"]: {} for pipeline in PIPELINES}
            self._last.clear()
            self._runs = {pipeline["key"]: {} for pipeline in PIPELINES}
            self._runs_reset.clear()
            self._seq = 0


trace_store = TraceStore()
