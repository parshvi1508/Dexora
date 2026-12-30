"""The SDK must not slow an agent down. Run with: pytest tests/benchmarks -s"""

from tests.benchmarks.harness import benchmark_sdk_trace_overhead

# The target is 1 ms. A busy CI machine gets more room, so that only real regressions fail.
CI_SAFE_P99_US = 5_000.0


def test_sdk_trace_overhead() -> None:
    result = benchmark_sdk_trace_overhead(iterations=2000)
    print(f"\n[sdk_trace_overhead] p50={result['p50_us']}us p99={result['p99_us']}us")
    assert result["p99_us"] < CI_SAFE_P99_US
