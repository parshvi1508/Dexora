"""In-process self-observability: ingestion rate, distinct from customer-facing
trace data (see dexora/server/api/observability.py for the aggregated endpoint).

Process-local, not shared across workers — consistent with this project's
single-process deployment target (see decisions-tradeoffs/); a multi-worker
deployment would need this moved into Redis, the same way DLQ depth already
lives there rather than in-process.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

request_metrics: dict[str, list[float]] = defaultdict(list)


def latency_summary() -> dict[str, dict[str, float | int]]:
    """Request times by route, from the last samples of this process."""
    result: dict[str, dict[str, float | int]] = {}
    for path, samples in request_metrics.items():
        if samples:
            s = sorted(samples)
            result[path] = {
                "count": len(s),
                "p50_ms": round(s[len(s) // 2], 1),
                "p99_ms": round(s[int(len(s) * 0.99)], 1),
                "avg_ms": round(sum(s) / len(s), 1),
            }
    return result


class IngestionMeter:
    """Tracks ingested-trace timestamps + span counts over a rolling window."""

    __slots__ = ("_window", "_events", "_lock", "_total_traces", "_total_spans")

    def __init__(self, window_seconds: float = 300.0) -> None:
        self._window = window_seconds
        self._events: deque[tuple[float, int]] = deque()  # (timestamp, span_count)
        self._lock = threading.Lock()
        self._total_traces = 0
        self._total_spans = 0

    def record(self, span_count: int = 0) -> None:
        now = time.time()
        with self._lock:
            self._events.append((now, span_count))
            self._total_traces += 1
            self._total_spans += span_count
            self._evict(now)

    def _evict(self, now: float) -> None:
        cutoff = now - self._window
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    def snapshot(self) -> dict[str, float | int]:
        now = time.time()
        with self._lock:
            self._evict(now)
            traces_in_window = len(self._events)
            spans_in_window = sum(c for _, c in self._events)
            total_traces = self._total_traces
            total_spans = self._total_spans

        rate_per_min = (traces_in_window / (self._window / 60.0)) if self._window else 0.0
        return {
            "window_seconds": self._window,
            "traces_in_window": traces_in_window,
            "spans_in_window": spans_in_window,
            "traces_per_minute": round(rate_per_min, 2),
            "total_traces_since_start": total_traces,
            "total_spans_since_start": total_spans,
        }


_meter = IngestionMeter()


def record_ingest(span_count: int = 0) -> None:
    _meter.record(span_count)


def ingestion_snapshot() -> dict[str, float | int]:
    return _meter.snapshot()
