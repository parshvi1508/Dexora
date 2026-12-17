# ADR-017: GZip Compression + Request Timing Middleware

## Context
SPEC 02 requires gzip response compression (min 1KB) and request duration tracking for /metrics endpoint.

## Decision
FastAPI GZipMiddleware (1000 byte threshold) + custom timing middleware logging X-Response-Time-Ms header + /metrics endpoint with p50/p99/avg.

## Layers
- **GZip**: Built-in FastAPI middleware, compresses responses >1KB
- **Timing**: time.perf_counter() before/after request, stored in defaultdict per path
- **Metrics**: /api/v1/metrics endpoint returns p50/p99/avg per endpoint, capped at 1000 samples

## Edge Cases
- Small responses (<1KB): skip compression (threshold prevents overhead on tiny responses)
- Metrics memory: capped at 1000 samples per path, oldest trimmed
- WebSocket: gzip middleware skips WS connections automatically
- Timing accuracy: perf_counter() monotonic, not affected by system clock changes

| Gain | Cost |
|------|------|
| 60-80% smaller JSON responses | CPU overhead for compression |
| Built-in latency tracking | Memory for metrics samples |
| No external Prometheus needed | No histogram buckets (simple percentiles) |
