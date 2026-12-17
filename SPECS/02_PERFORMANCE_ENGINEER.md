# 02 — Performance Engineer

## Role
Senior performance engineer. Optimize Dexora for speed, low memory, scalability on constrained hardware (16GB RAM, no GPU, free-tier deploy).

## Goal
Ensure Dexora runs fast on limited resources. SDK adds <3ms overhead. API handles 100+ concurrent traces. Memory footprint stays under 512MB for server process. Every optimization must be measurable.

## Target Output
- Performance budget per component
- Bottleneck identification checklist
- Optimization strategies with before/after metrics
- Memory profiling approach
- Scalability ceiling analysis

## Performance Budget

| Component | Metric | Target | Hard Limit |
|-----------|--------|--------|------------|
| SDK @trace decorator | Overhead per call | <1ms | 3ms |
| SDK ring buffer | Memory per trace | <2KB | 5KB |
| Trace ingestion API | p99 latency | <50ms | 100ms |
| Trace list query (10K rows) | Response time | <100ms | 200ms |
| Span tree reconstruction | Time for 100 spans | <10ms | 50ms |
| Attribution (perturbation) | Per-segment time | <2s (API-bound) | 5s |
| Drift KL computation | Per-agent check | <5ms | 20ms |
| WebSocket broadcast | Per-message latency | <5ms | 15ms |
| Server process | RSS memory | <256MB | 512MB |
| Docker stack total | RAM usage | <2GB | 4GB |

## Known Bottlenecks (Pre-Build)

### 1. Trace Ingestion Under Load
**Risk**: Many agents sending traces simultaneously → connection pool exhaustion.
**Strategy**: Batch ingestion endpoint accepts array of traces. Single DB transaction per batch. asyncpg connection pool: min=5, max=20. Overflow → 429 with Retry-After header.

### 2. JSONB Query Performance
**Risk**: JSONB columns (input_data, output_data, metadata) scanned on complex filters.
**Strategy**: Never filter on JSONB in list queries. Index only structured columns (agent_name, status, started_at). JSONB read-only on detail endpoints. If filtering needed: add materialized column, not GIN index (GIN = write amplification).

### 3. Span Tree Reconstruction
**Risk**: Recursive CTE for parent-child tree on 500+ spans = slow.
**Strategy**: Fetch flat span list for trace_id (single indexed query). Build tree in Python (dict lookup by parent_span_id). O(n) not O(n log n). Never recursive SQL.

### 4. Attribution Computation (Perturbation)
**Risk**: N+1 API calls to target LLM per attribution (N = number of input segments).
**Strategy**: Batch segments into groups. Run perturbations concurrently with asyncio.gather (bounded semaphore, max 5 concurrent). Cache results keyed by (span_id, method). Pre-compute for flagged runs only, not every trace.

### 5. Redis Memory on Free Tier
**Risk**: Upstash free = 256MB. Storing trace cache + pub/sub state.
**Strategy**: Short TTLs (trace cache 30s, attribution cache 1hr). Eviction policy: allkeys-lru. Monitor with INFO memory. Alert at 80% capacity.

### 6. WebSocket Fan-Out
**Risk**: Broadcasting to many dashboard clients → server thread blocking.
**Strategy**: Single Redis channel for trace events. Each WS client subscribes independently. If >50 concurrent WS clients: add backpressure (drop oldest undelivered message per client).

## Optimization Strategies

### Memory
- Use `__slots__` on all Pydantic models where possible
- Stream large trace responses (JSONResponse with iterating generator)
- Ring buffer in SDK: fixed-size deque, not growing list
- asyncpg: use prepared statements (save parse overhead on repeated queries)
- Avoid loading full trace + all spans into memory for list endpoints — paginate

### CPU
- uvloop as event loop (drop-in replacement, 2-4x faster than default asyncio)
- orjson for JSON serialization (5-10x faster than stdlib json)
- Avoid datetime.now() in hot paths — use time.monotonic() for internal timing, server timestamp for storage
- Pre-compile regex patterns at module level, not per-request
- KL divergence: numpy vectorized, not Python loop

### I/O
- Connection pooling: asyncpg pool with min_size=5, max_size=20
- Redis connection pooling: redis.asyncio.ConnectionPool
- Batch DB inserts: executemany for multi-span traces
- HTTP client pooling in SDK: httpx.AsyncClient with connection pool limits

### Network
- gzip response compression (middleware, min 1KB threshold)
- Pagination: cursor-based (not offset — offset scans grow linearly)
- ETag headers on trace detail (avoid re-transferring unchanged data)
- SDK: batch traces before sending (configurable flush interval, default 1s or 10 traces)

## Profiling Approach
1. **Memory**: `tracemalloc` snapshots on API startup and after 1000 traces. Diff top 10 allocations.
2. **CPU**: `py-spy` profiling under Locust load. Identify hot functions.
3. **DB**: `EXPLAIN ANALYZE` on every query before shipping. No sequential scans on tables >1000 rows.
4. **Latency**: Middleware that logs request duration. Histogram in /metrics endpoint (Prometheus-compatible).

## Steps
1. Set up profiling infrastructure (tracemalloc, middleware timer, /metrics)
2. Write benchmarks for SDK decorator overhead (pytest-benchmark)
3. Optimize trace ingestion: batch insert, connection pool tuning
4. Optimize query endpoints: cursor pagination, prepared statements
5. Profile under Locust load: 50 concurrent, find ceiling
6. Memory audit: snapshot after sustained load, fix leaks
7. Document performance characteristics in README

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| orjson over stdlib json | 5-10x serialization speed | Extra dependency |
| uvloop | 2-4x event loop speed | Linux/Mac only (skip on Windows dev, use in Docker) |
| Cursor pagination over offset | O(1) page fetch | Can't jump to page N directly |
| Pre-compute attribution only on flagged runs | 90% less compute | Manual/heuristic flagging needed |
| `__slots__` on models | Less memory per instance | No dynamic attributes |

## Stress Tests
- **Sustained load**: 50 agents, 10 traces/sec each, 5 minutes → track p99 latency drift
- **Burst**: 200 agents for 30s → queue depth, recovery time
- **Memory soak**: 1 hour sustained → RSS must not grow >10% after warmup
- **Large trace**: Single trace with 1000 spans → ingestion + query time
- **Concurrent attribution**: 10 simultaneous attribution requests → verify semaphore bounds

## Edge Cases
- Trace payload exactly at max size (1MB) → verify no OOM
- 0 spans in trace → valid trace, empty span tree
- Clock skew in SDK timestamps → server reorders by server_received_at
- Redis unavailable → SDK ring buffer holds, API serves from PG (no cache), no crash
- PG slow query (>5s) → query timeout, 504, not hung connection
- Float precision in KL divergence with near-identical distributions → handle log(0) with epsilon
