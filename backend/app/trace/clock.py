"""Monotonic run clock shared by every traced pipeline.

Wall-clock timestamps alone cannot answer "how long after start did this
happen"; ``time.perf_counter`` can, and it is immune to system clock changes.
Every trace event stores its offset in seconds from backend start, and the
startup markers give the timeline landmarks ("database ready", "OCR worker
listening") that make the boot sequence legible.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime


class ProcessClock:
    def __init__(self) -> None:
        self._started_perf = time.perf_counter()
        self._started_wall = datetime.utcnow()
        self._markers: list[dict] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ time
    def now(self) -> float:
        """Seconds elapsed since this process started (3 decimals)."""
        return round(time.perf_counter() - self._started_perf, 3)

    def mark(self, label: str) -> dict:
        """Record a boot/landmark marker on the timeline."""
        marker = {"at": self.now(), "label": label}
        with self._lock:
            self._markers.append(marker)
        return marker

    def reset(self) -> None:
        with self._lock:
            self._started_perf = time.perf_counter()
            self._started_wall = datetime.utcnow()
            self._markers.clear()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "started_at": self._started_wall.isoformat(),
                "now": self.now(),
                "markers": [dict(marker) for marker in self._markers],
            }


clock = ProcessClock()
