# 01 — Systems Architect

> **Hosting changed (30 December 2026).** The API runs on Render, Postgres on Neon, and Redis, which is optional, on Upstash: see ADR-070 and `DEPLOYMENT.md`.

## Role
Senior systems architect designing Dexora's infrastructure. Scalable architecture, minimal implementation that could realistically grow.

## Goal
Design complete system architecture for an AI agent observability tool with XAI attribution — deployable on free-tier resources today, scalable to paid infra tomorrow without rewrite.

## Target Output
- System architecture diagram (component + data flow)
- Component boundaries and responsibility map
- API contract (OpenAPI spec)
- Database schema (PostgreSQL)
- Caching strategy (Redis)
- Configuration system
- File/folder structure

## Constraints (Hard)
- **Local dev**: i7-8665U, 16GB RAM, no GPU, Windows 11
- **Deploy**: Free tier only (Neon PG, Upstash Redis, Render API)
- **No Ollama locally**: XAI inference = Kaggle GPU batch or CPU-friendly lightweight methods
- **Docker**: Max 3 services (API + PG + Redis). Total memory <4GB
- **SDK overhead**: <3ms per traced call
- **No frontend** until user designs it. API-first, dashboard-ready
- **LOC target**: Backend ~2600 LOC (server ~2100, SDK ~570, engines ~570 included in server). Every line must justify existence

## Architecture Decision Records

### ADR-1: PostgreSQL over SQLite
SQLite can't handle concurrent writes from async workers. PG free on Neon. PG also gives: JSONB for flexible trace payloads, full-text search via tsvector, LISTEN/NOTIFY for real-time (free pub/sub). No TimescaleDB — time-series queries use PG indexes + partitioning.

### ADR-2: Redis for Pub/Sub + Cache, Not Celery
Celery = extra worker process + broker overhead. 16GB RAM can't spare it. Instead: Redis pub/sub for async task dispatch, Python asyncio background tasks consume. Same reliability pattern, fewer moving parts. Upstash Redis free tier = 10K commands/day (sufficient for dev + demo).

### ADR-3: Asyncio Background Tasks over Celery Workers
FastAPI's BackgroundTasks for fire-and-forget. For heavier work (XAI computation): asyncio.create_task with a task registry. Redis as dead-letter queue for failed tasks. Trade-off: no built-in retry/backoff like Celery. Mitigate: implement simple exponential retry decorator (~20 lines).

### ADR-4: XAI Computation Strategy
Two paths:
1. **Lightweight (local CPU)**: Input perturbation with token-level masking. No model inference needed — uses API calls to target LLM. Slow but works anywhere.
2. **Heavy (Kaggle GPU)**: Attention extraction from open-weight models. Batch process, store results in PG. Dashboard reads pre-computed attributions.

Default to path 1 for live demo. Path 2 for deeper analysis (async, results cached).

### ADR-5: OpenTelemetry-Compatible but Not Dependent
SDK emits traces in OTel-compatible format (span_id, trace_id, parent_span_id, attributes). But does NOT require OTel collector. Direct emission to Dexora backend via HTTP (SDK is HTTP-only; server handles Redis internally). Can export to OTel if user wants Jaeger/Zipkin too.

## Component Map

```
dexora/
├── sdk/                    # Python SDK (pip installable)
│   ├── core.py             # @trace decorator, span context
│   ├── buffer.py           # Ring buffer for failure isolation
│   ├── emitter.py          # HTTP + Redis emitter
│   └── adapters/           # Framework adapters
│       ├── langchain.py
│       └── langgraph.py
├── server/                 # FastAPI backend
│   ├── main.py             # App factory, middleware, lifespan
│   ├── api/
│   │   ├── traces.py       # Trace CRUD + ingestion endpoint
│   │   ├── attributions.py # XAI attribution endpoints
│   │   ├── drift.py        # Drift detection endpoints
│   │   └── router.py       # Inference router endpoints
│   ├── core/
│   │   ├── db.py           # Async PG connection pool (asyncpg)
│   │   ├── redis.py        # Redis client wrapper
│   │   ├── config.py       # Pydantic Settings from env
│   │   └── tasks.py        # Async task runner + retry logic
│   ├── engines/
│   │   ├── xai.py          # Attribution engine (both paths)
│   │   ├── drift.py        # KL divergence drift detector
│   │   └── router.py       # Complexity classifier + routing
│   └── models/
│       ├── trace.py        # Pydantic models for traces/spans
│       ├── attribution.py  # Attribution score models
│       └── drift.py        # Drift alert models
├── migrations/             # Raw SQL migration files
├── tests/
│   ├── synthetic/          # 5 synthetic agents for XAI validation
│   ├── load/               # Locust stress test scripts
│   └── unit/
├── docker-compose.yml
├── Dockerfile
├── pyproject.toml
└── .env.example
```

## Data Flow

```
Agent Code + SDK
      │
      ▼ (async HTTP POST — SDK never touches Redis)
  FastAPI Ingestion Endpoint
      │
      ├──▶ PostgreSQL (trace + span storage)
      │
      └──▶ Server publishes Redis "trace:new"
              │
              ▼
        Background Task Runner
              │
              ├──▶ XAI Engine (attribution computation)
              │       └──▶ PostgreSQL (attribution scores)
              │
              └──▶ Drift Detector (KL divergence check)
                      └──▶ PostgreSQL (drift alerts)
```

## Database Schema (Core Tables)

```sql
-- Traces: one per agent run
CREATE TABLE traces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',  -- running|completed|failed
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    metadata JSONB DEFAULT '{}',
    total_tokens INTEGER DEFAULT 0,
    total_cost_usd NUMERIC(10,6) DEFAULT 0,
    model_used TEXT
);

-- Spans: individual steps within a trace
CREATE TABLE spans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trace_id UUID NOT NULL REFERENCES traces(id) ON DELETE CASCADE,
    parent_span_id UUID REFERENCES spans(id),
    name TEXT NOT NULL,
    span_type TEXT NOT NULL,  -- llm_call|tool_call|retrieval|chain
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    input_data JSONB,
    output_data JSONB,
    tokens_used INTEGER,
    model TEXT,
    metadata JSONB DEFAULT '{}'
);

-- Attributions: XAI scores linked to spans
CREATE TABLE attributions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    span_id UUID NOT NULL REFERENCES spans(id) ON DELETE CASCADE,
    method TEXT NOT NULL,  -- attention|perturbation
    input_segments JSONB NOT NULL,   -- [{text, start, end}]
    scores JSONB NOT NULL,            -- [float] parallel to segments
    computed_at TIMESTAMPTZ DEFAULT now(),
    confidence FLOAT
);

-- Drift baselines + alerts
CREATE TABLE drift_baselines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL UNIQUE,
    attribution_distribution JSONB NOT NULL,
    computed_at TIMESTAMPTZ DEFAULT now(),
    sample_count INTEGER NOT NULL
);

CREATE TABLE drift_alerts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    kl_divergence FLOAT NOT NULL,
    threshold FLOAT NOT NULL,
    triggered_at TIMESTAMPTZ DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    details JSONB
);

-- Indexes
CREATE INDEX idx_spans_trace_id ON spans(trace_id);
CREATE INDEX idx_spans_type ON spans(span_type);
CREATE INDEX idx_traces_agent ON traces(agent_name);
CREATE INDEX idx_traces_started ON traces(started_at DESC);
CREATE INDEX idx_attributions_span ON attributions(span_id);
CREATE INDEX idx_drift_alerts_agent ON drift_alerts(agent_name);
```

## API Design (Core Endpoints)

```
POST   /api/v1/traces/ingest     # SDK sends trace + spans (batch)
GET    /api/v1/traces             # List traces (paginated, filterable)
GET    /api/v1/traces/{id}        # Full trace with span tree
GET    /api/v1/traces/{id}/spans  # Flat span list for a trace
GET    /api/v1/spans/{id}/attribution  # Attribution scores for span
POST   /api/v1/attribution/compute     # Trigger XAI computation
GET    /api/v1/drift/{agent_name}      # Drift status for agent
POST   /api/v1/drift/baseline          # Set/update drift baseline
GET    /api/v1/router/classify         # Complexity classification
WS     /api/v1/ws/traces               # Live trace streaming
GET    /api/v1/health                  # Health check
```

## Caching Strategy
- **Redis**: Cache recent traces list (TTL 30s), attribution results (TTL 1hr), drift baselines (TTL 5min)
- **HTTP**: ETag on trace detail endpoints. 304 Not Modified for unchanged traces
- **In-memory**: LRU cache on complexity classifier predictions (functools.lru_cache)

## Steps (Build Order)
1. Schema + migrations (raw SQL files, applied via simple Python migrator)
2. FastAPI skeleton with health endpoint + DB pool + Redis connection
3. Trace ingestion endpoint (POST /ingest)
4. Trace query endpoints (GET /traces, GET /traces/{id})
5. Background task runner with retry logic
6. XAI attribution engine (perturbation path first)
7. Drift detection engine
8. WebSocket for live trace streaming
9. Inference router / complexity classifier

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| asyncpg over ORM | Speed, control, fewer LOC | Manual SQL, no migration auto-gen |
| Redis pub/sub over Celery | Less RAM, fewer services | No built-in dead-letter, manual retry |
| JSONB for trace payloads | Schema flexibility, fast iteration | Harder to enforce structure at DB level |
| No TimescaleDB | Free PG hosts, simpler | Manual time-range query optimization |
| Input perturbation over attention | Works with any model (API-based) | Slow (N+1 calls per attribution) |

## Stress Tests
- 100 concurrent trace ingestions → measure p99 latency
- 10K traces in DB → query list endpoint, target <200ms
- Redis down → verify ring buffer holds traces, replay on recovery
- PG connection pool exhaustion → verify graceful backoff
- Malformed trace payload → verify 422 with clear error, no crash

## Edge Cases
- Trace with 500+ spans (deeply nested agent chain) → recursive span tree must not stack overflow
- Span completes before parent → out-of-order span handling
- Duplicate trace_id from SDK retry → idempotent upsert
- Zero-length input for attribution → return empty scores, not error
- Agent name with special characters → sanitize for drift baseline key
- Clock skew between SDK and server → use server-side timestamps for ordering
- WebSocket client disconnects mid-stream → cleanup without blocking other clients
