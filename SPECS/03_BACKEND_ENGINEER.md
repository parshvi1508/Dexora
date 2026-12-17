# 03 — Backend Engineer

## Role
Senior backend engineer building Dexora's production-ready MVP. FastAPI + asyncpg + Redis. Minimal but scalable.

## Goal
Implement core backend: trace ingestion, storage, query, and real-time streaming. API-first design — dashboard connects later. Every endpoint production-grade (validation, error handling, pagination, auth-ready).

## Target Output
- Working FastAPI server with all core endpoints
- Database migrations + seed data
- SDK integration tests passing
- WebSocket live streaming
- <1500 LOC for entire server

## Constraints
- No ORM. Raw SQL via asyncpg
- No Celery. Asyncio background tasks
- Pydantic v2 for all models
- Configuration via env vars (.env file)
- Python 3.11+ (match Kaggle runtime)
- Every function <30 lines. Every module <200 lines

## Implementation Map

### Layer 1: Foundation (must work before anything else)
```
server/core/config.py    — Pydantic BaseSettings, all env vars
server/core/db.py        — asyncpg pool create/close, query helpers
server/core/redis.py     — redis.asyncio client, pub/sub helpers
server/main.py           — FastAPI app factory, lifespan (pool init/close)
```

### Layer 2: Trace Ingestion + Storage
```
server/models/trace.py   — TraceCreate, TraceResponse, SpanCreate, SpanResponse
server/api/traces.py     — POST /ingest, GET /traces, GET /traces/{id}
migrations/001_init.sql  — Core schema (traces, spans tables)
```

### Layer 3: XAI + Drift
```
server/models/attribution.py — AttributionResult, DriftAlert models
server/api/attributions.py   — GET /spans/{id}/attribution, POST /compute
server/api/drift.py          — GET /drift/{agent}, POST /drift/baseline
server/engines/xai.py        — Perturbation engine
server/engines/drift.py      — KL divergence calculator
migrations/002_xai.sql       — attributions, drift_baselines, drift_alerts
```

### Layer 4: Real-Time + Router
```
server/api/ws.py         — WebSocket /ws/traces
server/api/router.py     — GET /router/classify
server/engines/router.py — Complexity scoring
server/core/tasks.py     — Background task runner with retry
```

## API Contracts (Detail)

### POST /api/v1/traces/ingest
```json
// Request
{
  "trace_id": "uuid",           // SDK-generated, for idempotency
  "agent_name": "my-rag-agent",
  "status": "completed",
  "started_at": "ISO8601",
  "ended_at": "ISO8601",
  "metadata": {},
  "spans": [
    {
      "span_id": "uuid",
      "parent_span_id": "uuid|null",
      "name": "retrieve_documents",
      "span_type": "retrieval",
      "started_at": "ISO8601",
      "ended_at": "ISO8601",
      "input_data": {"query": "..."},
      "output_data": {"docs": [...]},
      "tokens_used": 150,
      "model": "gpt-4",
      "metadata": {}
    }
  ]
}

// Response: 201
{"trace_id": "uuid", "spans_ingested": 5}

// Duplicate trace_id: 200 (idempotent, no error)
```

### GET /api/v1/traces
```
Query params: ?agent_name=X&status=completed&cursor=abc&limit=50
Response: {traces: [...], next_cursor: "xyz"|null}
```

### GET /api/v1/traces/{id}
```
Response: {trace: {...}, spans: [{...children: [...]}]}  // nested tree
ETag header for caching
```

### WS /api/v1/ws/traces
```
// Server sends on new trace ingested:
{"event": "trace.new", "data": {trace_summary}}
{"event": "trace.updated", "data": {trace_summary}}
{"event": "attribution.ready", "data": {span_id, method}}
{"event": "drift.alert", "data": {agent_name, kl_divergence}}
```

## Error Handling Pattern
```python
# Standard error response
{"error": {"code": "TRACE_NOT_FOUND", "message": "...", "detail": {}}}

# HTTP codes used:
# 200 OK, 201 Created, 304 Not Modified
# 400 Bad Request, 404 Not Found, 409 Conflict, 422 Validation Error
# 429 Too Many Requests (with Retry-After)
# 500 Internal Server Error (never expose internals)
# 503 Service Unavailable (DB/Redis down)
```

## Steps
1. `config.py` + `.env.example` with all settings
2. `db.py` with asyncpg pool, `execute`, `fetch_one`, `fetch_all` helpers
3. `redis.py` with connection + pub/sub helpers
4. `main.py` app factory with lifespan events (pool up/down)
5. Migration runner (apply SQL files in order, track in `_migrations` table)
6. `001_init.sql` schema
7. Trace models (Pydantic v2)
8. `POST /ingest` endpoint with batch span insert
9. `GET /traces` with cursor pagination
10. `GET /traces/{id}` with span tree builder
11. WebSocket endpoint + Redis subscription
12. `002_xai.sql` schema
13. Attribution + drift endpoints
14. Background task runner
15. Health endpoint with DB + Redis ping
16. Integration tests

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| Raw asyncpg | Full control, speed, fewer LOC | Write SQL manually, no auto-migration |
| Single ingest endpoint (trace + spans) | One network call per trace | Larger payload, all-or-nothing |
| Span tree built in Python not SQL | Faster, no recursive CTE | Extra memory for dict |
| JSONB for input/output data | Flexible, no schema migrations for payload changes | No DB-level type checking |
| Cursor pagination | Scales to millions | No "jump to page N" |
| API key auth in MVP | Secure from day one (sha256 hashed, scoped ingest/admin) | Key management overhead |

## Stress Tests
- Ingest 1000 traces with 10 spans each in 60s → no errors, no timeouts
- Query traces with 50K rows → cursor pagination <200ms per page
- 20 concurrent WebSocket clients → all receive events within 100ms
- Ingest malformed JSON → 422, no crash, no partial write
- DB connection pool at max → 429 with Retry-After, no hang

## Edge Cases
- Trace with 0 spans → valid, stored, queryable
- Span with parent_span_id pointing to non-existent span → store it, flag inconsistency in metadata
- Very large input_data (500KB JSONB) → reject >1MB, warn >100KB in response header
- Unicode in agent_name → accept, normalize to NFC
- Concurrent ingest of same trace_id → idempotent upsert (ON CONFLICT DO NOTHING)
- Server restart mid-ingestion → client retries, idempotency key prevents duplicates
- Empty cursor parameter → return first page
- Negative limit parameter → clamp to 1
- Span started_at after ended_at → accept (clock skew possible), log warning
