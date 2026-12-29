# Dexora Engineering Benchmarks

## SDK Trace Overhead

- Target: p99 < 1000us (the "<1ms overhead" claim in `dexora/sdk/core.py`, `dexora/sdk/__init__.py`, and ADR-005)
- Measured over 2000 calls: p50=60.1us p95=145.7us p99=399.3us mean=79.07us max=5648.5us
- **Meets target: YES**

## Attribution Latency (PerturbationEngine.compute_segmented, fallback mode)

| Segments | Repeats | p50 (us) | p95 (us) | p99 (us) | mean (us) |
|---|---|---|---|---|---|
| 2 | 15 | 1070.0 | 6025.6 | 6025.6 | 1413.24 |
| 4 | 15 | 4187.7 | 4667.9 | 4667.9 | 4243.43 |
| 6 | 15 | 1663.1 | 2259.5 | 2259.5 | 1740.85 |

## Attribution Consistency (determinism, fallback mode)

- 50 repeated runs on identical 4-segment input
- max absolute score difference across runs: 0.0
- **Deterministic: YES**
