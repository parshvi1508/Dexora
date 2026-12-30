"""How much time @trace adds to a call (ADR-011: below 1 ms).

Usage:
    python -m tests.benchmarks.harness

Outputs: tests/benchmarks/results.json, tests/benchmarks/report.md
"""

from __future__ import annotations

import contextlib
import json
import statistics
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import dexora.sdk.core as sdk_core
from dexora.sdk.core import DexoraClient, trace
from dexora.sdk.emitter import Emitter


class NoopEmitter(Emitter):
    """Discards everything. Isolates SDK hot-path overhead from network I/O."""

    async def emit(self, payload: dict[str, Any]) -> bool:
        return True

    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int:
        return len(payloads)

    async def close(self) -> None:
        pass


@contextlib.contextmanager
def _temporary_sdk_client(client: DexoraClient) -> Iterator[None]:
    """Swap the SDK's module-level default client for the duration of a benchmark."""
    previous = sdk_core._default_client
    sdk_core._default_client = client
    try:
        yield
    finally:
        sdk_core._default_client = previous


def _percentiles(samples_ns: list[float]) -> dict[str, float]:
    s = sorted(samples_ns)
    n = len(s)
    return {
        "p50_us": round(s[n // 2] / 1_000, 2),
        "p95_us": round(s[int(n * 0.95)] / 1_000, 2),
        "p99_us": round(s[min(int(n * 0.99), n - 1)] / 1_000, 2),
        "mean_us": round(statistics.mean(s) / 1_000, 2),
        "max_us": round(max(s) / 1_000, 2),
    }


@trace(name="bench_noop", span_type="chain")
def _traced_noop(x: int) -> int:
    return x + 1


def benchmark_sdk_trace_overhead(iterations: int = 2000) -> dict[str, Any]:
    """Per-call overhead of @trace on a trivial sync function.

    Buffer sized to the iteration count so no flush is ever triggered mid-run:
    this isolates decorator + span-capture + buffer-append cost from the
    emitter's I/O, which the SDK defers asynchronously by design.
    """
    client = DexoraClient(
        emitter=NoopEmitter(),
        buffer_size=iterations + 100,
        flush_threshold=iterations + 100,
        scrub_pii=False,
    )

    samples_ns: list[float] = []
    with _temporary_sdk_client(client):
        for _ in range(64):  # warmup, excluded from measurement
            _traced_noop(1)
        for i in range(iterations):
            t0 = time.perf_counter_ns()
            _traced_noop(i)
            samples_ns.append(time.perf_counter_ns() - t0)

    stats = _percentiles(samples_ns)
    target_us = 1000.0  # the "<1ms" claim in core.py / ADR-005 / sdk/__init__.py
    return {
        "name": "sdk_trace_overhead",
        "iterations": iterations,
        "target_p99_us": target_us,
        "meets_target": stats["p99_us"] < target_us,
        **stats,
    }


def _render_report(ov: dict[str, Any]) -> str:
    return "\n".join(
        [
            "# SDK overhead",
            "",
            "- Target: p99 below 1 ms per traced call (ADR-011)",
            f"- Measured over {ov['iterations']} calls: p50={ov['p50_us']}us p95={ov['p95_us']}us "
            f"p99={ov['p99_us']}us mean={ov['mean_us']}us max={ov['max_us']}us",
            f"- **Meets target: {'YES' if ov['meets_target'] else 'NO'}**",
            "",
        ]
    )


def main() -> None:
    data = benchmark_sdk_trace_overhead()

    out_dir = Path(__file__).parent
    (out_dir / "results.json").write_text(json.dumps(data, indent=2))
    report = _render_report(data)
    (out_dir / "report.md").write_text(report)
    print(report)
    print(f"\nResults saved: {out_dir / 'results.json'}")
    print(f"Report saved: {out_dir / 'report.md'}")


if __name__ == "__main__":
    main()
