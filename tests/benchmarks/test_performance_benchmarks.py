"""Pytest suite for tests/benchmarks/harness.py. Run with: pytest tests/benchmarks -s

Produces concrete numbers (not vague claims) for the SDK overhead and
attribution engine performance/determinism properties documented elsewhere
(core.py, sdk/__init__.py, ADR-005, xai.py NON_DETERMINISTIC_RUNS).
"""

from __future__ import annotations

import pytest

from tests.benchmarks.harness import (
    benchmark_attribution_consistency,
    benchmark_attribution_latency,
    benchmark_sdk_trace_overhead,
)

# Generous relative to the documented "<1ms" target so this doesn't flake on a
# loaded CI box; the actual measured number is always printed and asserted to
# exist in the report, so regressions several multiples over target are caught.
CI_SAFE_P99_US = 5_000.0


def test_sdk_trace_overhead() -> None:
    result = benchmark_sdk_trace_overhead(iterations=2000)
    print(
        f"\n[sdk_trace_overhead] p50={result['p50_us']}us p99={result['p99_us']}us "
        f"mean={result['mean_us']}us (target p99<{result['target_p99_us']}us)"
    )
    assert result["p99_us"] < CI_SAFE_P99_US, (
        f"@trace overhead regressed: p99={result['p99_us']}us (CI ceiling {CI_SAFE_P99_US}us)"
    )


@pytest.mark.asyncio
async def test_attribution_latency() -> None:
    result = await benchmark_attribution_latency(segment_counts=[2, 4, 6], repeats=10)
    for row in result["by_segment_count"]:
        print(
            f"\n[attribution_latency] segments={row['segments']} p50={row['p50_us']}us "
            f"p99={row['p99_us']}us"
        )
        assert row["p99_us"] > 0.0


@pytest.mark.asyncio
async def test_attribution_consistency_is_deterministic() -> None:
    """Fallback-mode (no LLM key) attribution must be exactly reproducible.

    This is what makes failure replay (replaying a failed trace's spans and
    recomputing attribution) trustworthy: if this regresses, replay would
    silently produce different attribution scores than the original trace.
    """
    result = await benchmark_attribution_consistency(runs=30, n_segments=4)
    print(
        f"\n[attribution_consistency] runs={result['runs']} max_abs_diff={result['max_abs_diff']}"
    )
    assert result["deterministic"], (
        f"attribution scores vary across identical runs: max_abs_diff={result['max_abs_diff']}"
    )
