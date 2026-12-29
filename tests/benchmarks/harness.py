"""Agent evaluation benchmarks: SDK overhead, attribution latency, attribution consistency.

Validates concrete, numeric claims made elsewhere in the codebase:
  - sdk/__init__.py + core.py docstrings: "<1ms overhead"
  - ADR-005: "<1ms overhead" for the SDK tracing path
  - xai.py: perturbation attribution is deterministic in fallback mode (no LLM
    configured), which is what tests/synthetic relies on for reproducible scores.

Usage:
    python -m tests.benchmarks.harness

Outputs: tests/benchmarks/results.json, tests/benchmarks/report.md
"""

from __future__ import annotations

import asyncio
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
from dexora.server.engines.xai import PerturbationEngine

DOC_CHUNKS = [
    "ai_safety_policy.md (chunk 1): Human oversight requirements",
    "ai_safety_policy.md (chunk 2): Drift monitoring threshold 0.15",
    "product_documentation.md (chunk 1): Trace capture overview",
    "product_documentation.md (chunk 2): Attribution analysis method",
    "company_faq.md (chunk 1): Tech stack Python/TypeScript",
    "deployment_guide.md (chunk 1): Docker setup steps",
]
QUERIES = ["What is our AI safety policy on drift monitoring?", "How do I deploy Dexora?"]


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


def _demo_segments(n: int) -> list[dict[str, str]]:
    chunks = (DOC_CHUNKS * ((n // len(DOC_CHUNKS)) + 1))[:n]
    return [{"text": c, "label": f"doc_{i}"} for i, c in enumerate(chunks)]


async def benchmark_attribution_latency(
    segment_counts: list[int] | None = None,
    repeats: int = 15,
) -> dict[str, Any]:
    """Latency of PerturbationEngine.compute_segmented over demo-shaped input sizes."""
    segment_counts = segment_counts or [2, 4, 6]
    engine = PerturbationEngine()
    results = []

    for n in segment_counts:
        segments = _demo_segments(n)
        query = QUERIES[n % len(QUERIES)].lower().rstrip("?")
        output_text = f"Based on the documentation, {query}..."
        samples_ns: list[float] = []
        for _ in range(repeats):
            t0 = time.perf_counter_ns()
            await engine.compute_segmented(segments, output_text)
            samples_ns.append(time.perf_counter_ns() - t0)
        results.append({"segments": n, "repeats": repeats, **_percentiles(samples_ns)})

    return {"name": "attribution_latency", "by_segment_count": results}


async def benchmark_attribution_consistency(runs: int = 50, n_segments: int = 4) -> dict[str, Any]:
    """Run identical input through PerturbationEngine repeatedly; scores must match exactly
    in fallback mode (no LLM key configured), since the fallback path is pure text diffing
    with no randomness. A nonzero max_abs_diff here would mean a determinism regression —
    which would silently break trace replay (see failure-replay) and the synthetic accuracy
    suite's assumption of reproducible scores.
    """
    engine = PerturbationEngine()
    segments = _demo_segments(n_segments)
    output_text = f"Based on the documentation, {QUERIES[0].lower().rstrip('?')}..."

    all_scores: list[list[float]] = []
    for _ in range(runs):
        result = await engine.compute_segmented(segments, output_text)
        all_scores.append(result.scores)

    baseline = all_scores[0]
    max_abs_diff = 0.0
    for scores in all_scores[1:]:
        if len(scores) == len(baseline):
            diffs = (abs(a - b) for a, b in zip(scores, baseline))
            max_abs_diff = max(max_abs_diff, max(diffs, default=0.0))
        else:
            max_abs_diff = float("inf")

    return {
        "name": "attribution_consistency",
        "runs": runs,
        "n_segments": n_segments,
        "baseline_scores": baseline,
        "max_abs_diff": max_abs_diff,
        "deterministic": max_abs_diff == 0.0,
    }


async def run_all() -> dict[str, Any]:
    return {
        "sdk_trace_overhead": benchmark_sdk_trace_overhead(),
        "attribution_latency": await benchmark_attribution_latency(),
        "attribution_consistency": await benchmark_attribution_consistency(),
    }


def _render_report(data: dict[str, Any]) -> str:
    ov = data["sdk_trace_overhead"]
    lat = data["attribution_latency"]
    con = data["attribution_consistency"]

    lines = [
        "# Dexora Engineering Benchmarks",
        "",
        "## SDK Trace Overhead",
        "",
        f"- Target: p99 < {ov['target_p99_us']:.0f}us "
        f'(the "<1ms overhead" claim in `dexora/sdk/core.py`, '
        f"`dexora/sdk/__init__.py`, and ADR-005)",
        f"- Measured over {ov['iterations']} calls: p50={ov['p50_us']}us p95={ov['p95_us']}us "
        f"p99={ov['p99_us']}us mean={ov['mean_us']}us max={ov['max_us']}us",
        f"- **Meets target: {'YES' if ov['meets_target'] else 'NO'}**",
        "",
        "## Attribution Latency (PerturbationEngine.compute_segmented, fallback mode)",
        "",
        "| Segments | Repeats | p50 (us) | p95 (us) | p99 (us) | mean (us) |",
        "|---|---|---|---|---|---|",
    ]
    for row in lat["by_segment_count"]:
        lines.append(
            f"| {row['segments']} | {row['repeats']} | {row['p50_us']} | {row['p95_us']} | "
            f"{row['p99_us']} | {row['mean_us']} |"
        )

    lines += [
        "",
        "## Attribution Consistency (determinism, fallback mode)",
        "",
        f"- {con['runs']} repeated runs on identical {con['n_segments']}-segment input",
        f"- max absolute score difference across runs: {con['max_abs_diff']}",
        f"- **Deterministic: {'YES' if con['deterministic'] else 'NO'}**",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    data = asyncio.run(run_all())

    out_dir = Path(__file__).parent
    (out_dir / "results.json").write_text(json.dumps(data, indent=2))
    report = _render_report(data)
    (out_dir / "report.md").write_text(report)
    print(report)
    print(f"\nResults saved: {out_dir / 'results.json'}")
    print(f"Report saved: {out_dir / 'report.md'}")


if __name__ == "__main__":
    main()
