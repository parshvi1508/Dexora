# ADR-010: 3-Tier Caching Strategy

> **Update (30 December 2026)**: Redis is optional, and the ETag for a trace is built. The host is Upstash (ADR-070).

## Context
Multiple cache-worthy endpoints with different TTL needs. Redis for shared cache, in-process for hot paths.

## Decision
3-tier: Redis (shared, TTL-based), HTTP ETag (future), LRU in-process (complexity classifier).

## Layers
- **Redis L1**: Trace list (30s), attribution (1hr), drift status (5min)
- **LRU L2**: ComplexityClassifier (1024 entries, in-process, zero latency)
- **ETag L3**: Future addition for trace detail endpoints

## Edge Cases
- Redis down: cache miss, serve from PG, no crash
- Cache stampede: short TTL (30s) limits thundering herd window
- Stale attribution: 1hr TTL acceptable (attributions rarely recomputed)
- LRU eviction: 1024 entries max, oldest evicted first

| Gain | Cost |
|------|------|
| Sub-5ms cache hits | Redis memory on free tier (256MB) |
| LRU: zero-latency classification | Stale data within TTL window |
| Layered invalidation | Cache invalidation complexity |
