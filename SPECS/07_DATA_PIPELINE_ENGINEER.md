# 07 — Data Pipeline Engineer

## Role
Senior data pipeline engineer. Design and build Dexora's trace ingestion pipeline — from SDK emission to database storage, with async processing, failure isolation, and replay capability.

## Goal
Build reliable async data pipeline: SDK → transport → ingestion → storage → processing. Zero data loss under failure. <3ms SDK overhead. Handles burst traffic without backpressure reaching user's agent code.

## Target Output
- SDK trace emission system (HTTP + Redis dual path)
- Ring buffer for failure isolation
- Batch ingestion pipeline
- Async task processing with retry
- Dead-letter queue for failed tasks
- <400 LOC for SDK, <200 LOC for pipeline

## Pipeline Architecture

```
Agent Process (User's Code)
    │
    └── @trace decorator
         │
         ├── Span context manager (timing, nesting)
         │
         └── Trace Emitter (async, non-blocking)
              │
              ├─── Primary: HTTP POST to /api/v1/traces/ingest
              │    (batch: flush every 1s or 10 traces, whichever first)
              │
              └─── Fallback: Ring Buffer (in-memory deque)
                   (activates if HTTP fails, replays on recovery)
```

## SDK Core Design

### @trace Decorator
```
Responsibilities:
1. Generate span_id (UUID4)
2. Capture parent_span_id from context var
3. Record start_time (monotonic clock)
4. Set context var for child spans
5. Capture function input (args/kwargs, truncated to 10KB)
6. Execute wrapped function
7. Capture output (truncated to 10KB)
8. Record end_time, compute duration
9. Emit span to emitter (fire-and-forget, never blocks)
10. Restore parent context var
```

**Overhead budget**: Steps 1-5 and 7-10 must complete in <1ms. Step 6 is user code.

### Context Propagation
- Python `contextvars.ContextVar` for parent_span_id
- Automatically creates span hierarchy from nested @trace calls
- Thread-safe. Async-safe.
- No global state. Each trace context is isolated.

```python
_current_span: ContextVar[Optional[str]] = ContextVar('current_span', default=None)
_current_trace: ContextVar[Optional[str]] = ContextVar('current_trace', default=None)
```

### Ring Buffer
- `collections.deque(maxlen=1000)` — fixed memory, O(1) append
- Activated when HTTP emitter fails (connection error, timeout, 5xx)
- Replays buffered traces when connection recovers
- Recovery check: every 5s, ping /health. If 200, flush buffer
- Max buffer = 1000 traces. If full, oldest dropped (log warning)
- **Memory**: ~1000 traces * ~2KB = ~2MB max. Negligible.

### Batch Emitter
```
Configuration:
- flush_interval: 1.0s (default)
- flush_size: 10 traces (default)
- max_retry: 3
- retry_backoff: exponential (1s, 2s, 4s)
- timeout: 5s per HTTP request
- endpoint: http://localhost:8000/api/v1/traces/ingest
```

**Flush triggers** (whichever comes first):
1. Buffer reaches flush_size
2. flush_interval timer fires
3. User calls `dexora.flush()` explicitly
4. Process exit (atexit handler)

### Framework Adapters

Each adapter = thin wrapper mapping framework callbacks to @trace.

**LangChain adapter** (~50 LOC):
```
Wraps: BaseCallbackHandler
Maps:
  on_llm_start → @trace(span_type="llm_call")
  on_tool_start → @trace(span_type="tool_call")  
  on_retriever_start → @trace(span_type="retrieval")
  on_chain_start → @trace(span_type="chain")
  on_*_end → close corresponding span
  on_*_error → close span with error status
```

**LangGraph adapter** (~50 LOC):
```
Wraps: LangGraph's event system
Maps:
  node execution → @trace(span_type="chain", name=node_name)
  edge traversal → span metadata (from_node, to_node)
  tool calls within nodes → delegated to LangChain adapter
```

## Server-Side Pipeline

### Ingestion Endpoint Flow
```
POST /api/v1/traces/ingest
    │
    ├── Validate payload (Pydantic, <1ms)
    │
    ├── Check idempotency (trace_id exists? → 200 OK, skip)
    │
    ├── Batch INSERT trace + spans (single transaction)
    │   └── executemany for spans (faster than individual inserts)
    │
    ├── Publish to Redis: "trace:new" channel
    │   └── Payload: {trace_id, agent_name, span_count}
    │
    └── Return 201 {trace_id, spans_ingested}
```

### Async Task Processing
```
Background Task Runner (asyncio)
    │
    ├── Subscribes to Redis "trace:new" channel
    │
    ├── On message:
    │   ├── Check: should this trace get attribution?
    │   │   └── Heuristic: failed traces, traces with >3 tool calls, random 10% sample
    │   │
    │   ├── If yes: dispatch XAI computation task
    │   │   └── Runs in asyncio.create_task with retry wrapper
    │   │
    │   └── Always: update drift detector
    │       └── KL divergence check against baseline
    │
    └── On failure:
        ├── Retry with exponential backoff (max 3)
        └── After max retries: push to dead-letter list in Redis
```

### Dead-Letter Queue
- Redis LIST: `dexora:dlq`
- Failed tasks stored as JSON: `{task_type, payload, error, attempts, last_attempt_at}`
- Admin endpoint: `GET /api/v1/admin/dlq` — list failed tasks
- Admin endpoint: `POST /api/v1/admin/dlq/retry` — replay failed tasks
- Auto-purge: tasks older than 7 days removed by background sweep

### Retry Wrapper (~20 LOC)
```python
async def with_retry(coro_fn, max_retries=3, base_delay=1.0):
    for attempt in range(max_retries + 1):
        try:
            return await coro_fn()
        except Exception as e:
            if attempt == max_retries:
                raise  # let caller handle (DLQ)
            delay = base_delay * (2 ** attempt)
            await asyncio.sleep(delay)
```

## Data Serialization

### Trace Wire Format (SDK → Server)
```json
{
  "trace_id": "550e8400-e29b-41d4-a716-446655440000",
  "agent_name": "my-rag-agent",
  "status": "completed",
  "started_at": "2026-12-11T10:00:00Z",
  "ended_at": "2026-12-11T10:00:02.5Z",
  "metadata": {"framework": "langchain", "sdk_version": "0.1.0"},
  "spans": [...]
}
```

- Timestamps: ISO 8601 with timezone (always UTC)
- UUIDs: v4, lowercase, with hyphens
- Serialization: orjson on server, stdlib json in SDK (no extra dependency for SDK users)

## Steps
1. SDK core: `@trace` decorator + context propagation
2. Ring buffer implementation
3. Batch HTTP emitter with flush logic
4. atexit handler for graceful shutdown
5. LangChain adapter
6. LangGraph adapter
7. Server ingestion endpoint (batch insert)
8. Redis pub/sub for trace events
9. Background task runner with subscription
10. Retry wrapper
11. Dead-letter queue (Redis LIST)
12. Admin DLQ endpoints
13. SDK integration test: trace a mock agent, verify in DB

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| HTTP over Redis for primary transport | Simpler SDK setup (no Redis needed in user's env) | Slightly higher latency than direct Redis |
| Ring buffer (deque) over disk queue | Zero I/O overhead, fast | Lost on process crash (acceptable for observability data) |
| Batch emit over single-trace emit | Fewer HTTP calls, less overhead | Up to 1s delay before trace appears in dashboard |
| contextvars over thread-local | Works with asyncio + threading | Python 3.7+ only (acceptable) |
| Random 10% sampling for auto-attribution | Keeps compute costs low | Miss some interesting traces |
| Redis LIST for DLQ over dedicated queue | No extra service | No priority, FIFO only |

## Stress Tests
- 50 concurrent agents, 10 traces/sec each → pipeline handles 500 traces/sec without drops
- Kill Redis mid-pipeline → ring buffer holds traces, replays within 30s of recovery
- Flood 10K traces in 10s → batch emitter groups efficiently, server processes without OOM
- SDK overhead benchmark: 10K @trace calls, measure total overhead < 10s (< 1ms each)
- DLQ with 100 failed tasks → retry endpoint processes all, verify in DB
- Large span payload (100KB input_data) → truncation to 10KB at SDK level, no server rejection

## Edge Cases
- Nested @trace 50 levels deep → context var chain works, no stack overflow
- @trace on async generator → handle generator protocol correctly (trace full iteration)
- @trace on class method → handle `self` argument (don't include in captured input)
- SDK used without server running → ring buffer fills, warning logged, agent code unaffected
- Two traces with same trace_id but different spans → idempotent insert on trace, ignore duplicate
- Emitter flush during process signal (SIGTERM) → atexit handler fires, best-effort flush
- Very fast function (<0.1ms) → still captured, duration may be 0.0 (valid)
- Exception in traced function → span captured with error status, exception re-raised to user
- Thread pool executor + @trace → contextvars copied to threads automatically (Python 3.12+), manual copy for older versions
