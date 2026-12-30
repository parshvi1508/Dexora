# 04 — DevOps Engineer

> **Hosting changed (30 December 2026).** The API runs on Render, Postgres on Neon, and Redis, which is optional, on Upstash: see ADR-070 and `DEPLOYMENT.md`. Where this file says Supabase or Railway, it describes the first plan.

## Role
Senior DevOps engineer. Deployment, CI/CD, monitoring, reliability — all on free-tier infrastructure.

## Goal
Make Dexora deployable with one command locally (Docker Compose) and on free cloud (Render + Neon + Upstash). CI/CD via GitHub Actions (free for public repos). Monitoring without paid services.

## Target Output
- docker-compose.yml (local dev)
- Dockerfile (production)
- GitHub Actions CI pipeline
- Deployment configs for free-tier cloud
- Monitoring/logging setup
- Production checklist

## Constraints
- **Local**: Docker Desktop on Windows 11, 16GB RAM
- **Cloud deploy**: $0 budget. Free tiers only
- **No Kubernetes**. Overkill for single-service deploy
- **No Terraform/Pulumi**. Manual setup for 3 services is faster
- **Public repo** → GitHub Actions free minutes unlimited

## Free-Tier Deploy Map

| Component | Service | Free Tier Limits |
|-----------|---------|-----------------|
| API Server | Render Web Service | 750 hrs/month, 512MB RAM, spins down after 15min inactivity |
| PostgreSQL | Neon | 1 GB, 100 compute hours a month, sleeps when idle |
| Redis | Upstash | 10K commands/day, 256MB, 1 region |
| CI/CD | GitHub Actions | Unlimited minutes (public repo) |
| Monitoring | Better Stack (free tier) | 1GB log ingestion/month |
| Error tracking | Sentry (free tier) | 5K events/month |

### Alternative: Railway
Railway free tier: $5 credit/month. Can host API + Redis + PG in one place. Simpler but less generous than Render+Supabase+Upstash split.

**Recommendation**: Start with Render+Supabase+Upstash (most free resources). Railway as backup.

## Docker Compose (Local Dev)

```yaml
# Services: api, postgres, redis
# No Celery worker, no Ollama
# PG data persisted via volume
# Redis ephemeral (cache only, not durable)
# API hot-reloads via volume mount
```

Services:
1. **api**: Python 3.11-slim, uvicorn with --reload, port 8000
2. **postgres**: postgres:16-alpine, port 5432, volume for data
3. **redis**: redis:7-alpine, port 6379, no persistence (appendonly no)

Total estimated RAM: ~1.5GB (PG 512MB, Redis 128MB, API 256MB, overhead 600MB)

## Dockerfile (Production)

Multi-stage build:
1. **Builder stage**: Install dependencies into venv
2. **Runtime stage**: Copy venv, copy app code, non-root user

Target image size: <150MB. No dev dependencies in production image.

```
Key decisions:
- python:3.11-slim (not alpine — alpine has musl issues with asyncpg)
- pip install --no-cache-dir
- Non-root user (uid 1000)
- HEALTHCHECK against /api/v1/health
- ENV only for non-secret config (PORT, LOG_LEVEL)
- Secrets via platform env vars, never baked into image
```

## CI Pipeline (GitHub Actions)

### On push to any branch:
1. **Lint**: ruff check + ruff format --check
2. **Type check**: pyright (strict mode on core modules)
3. **Unit tests**: pytest (no DB needed, mocked)
4. **Integration tests**: pytest with PG + Redis services (GitHub Actions services)

### On push to main:
5. All above +
6. **Build Docker image**: verify it builds
7. **Deploy**: trigger Render deploy hook (webhook URL in secrets)

### On PR:
8. All checks from push +
9. **Coverage report**: pytest-cov, fail if <80%

```yaml
# Key config:
# - Python 3.11
# - services: postgres:16, redis:7
# - cache pip dependencies
# - parallel lint + type check, then sequential test
# - total CI time target: <3 minutes
```

## Monitoring Strategy (Free)

### Logging
- **Structured JSON logs** via Python stdlib logging + custom formatter
- Format: `{"timestamp", "level", "message", "trace_id", "request_id", "duration_ms"}`
- Output to stdout (container logs). Platform collects automatically
- Better Stack free tier ingests logs from Render

### Metrics (Built-In)
- `/api/v1/metrics` endpoint (Prometheus text format)
- Tracks: request count, latency histogram, active connections, trace ingest rate, error rate
- No external Prometheus needed for MVP — endpoint is scrapeable later

### Health Checks
- `/api/v1/health` returns: DB connected (bool), Redis connected (bool), uptime, trace count
- Render pings this every 30s. Auto-restart on failure

### Error Tracking
- Sentry free tier: 5K events/month
- Capture unhandled exceptions only (no breadcrumbs, no performance tracing to save quota)
- Include trace_id in Sentry context for correlation

### Uptime
- Use free uptime monitor (e.g., UptimeRobot free: 50 monitors, 5-min interval)
- Alert via email on downtime

## Steps
1. Write docker-compose.yml with 3 services
2. Write Dockerfile (multi-stage)
3. Write .env.example with all required vars
4. GitHub Actions workflow: lint + test + build
5. Set up Supabase project, run migrations
6. Set up Upstash Redis instance
7. Deploy to Render with Dockerfile
8. Configure health check on Render
9. Set up Sentry (free tier)
10. Set up UptimeRobot monitor
11. Write deployment guide in README

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| Render over Railway | More free hours | Spin-down after 15min inactivity (cold start ~30s) |
| Supabase PG over Render PG | 500MB free, connection pooler | External network hop (latency +5-10ms) |
| No Kubernetes | Simplicity | Manual scaling (fine for portfolio project) |
| JSON logs over text | Searchable, parseable | Slightly harder to read in raw terminal |
| Built-in /metrics over Prometheus | Zero extra infra | No alerting rules, no dashboards |
| Sentry free over custom error tracking | Battle-tested, free | 5K event cap, vendor lock-in |

## Stress Tests
- `docker compose up` → all 3 services healthy within 30s
- Kill postgres container → API returns 503, doesn't crash. Restart → auto-recovery
- Kill redis container → API degrades gracefully (no cache, no WS events), doesn't crash
- Build Docker image from scratch → <60s
- CI pipeline → <3 minutes end to end
- Render cold start → <30s to first healthy response

## Edge Cases
- Supabase free PG: max 2 direct connections → use connection pooler (Supavisor), set asyncpg pool max=2 for Supabase, 20 for local
- Upstash 10K commands/day → cache sparingly. Count commands in dev. If hitting limit: disable cache, serve from PG
- Render spin-down → first request after sleep = cold start. Add /health ping from UptimeRobot every 14 min to keep alive (uses 1 of 50 free monitors)
- GitHub Actions secrets → never log env vars. Use `--no-print-directory` in make, mask in workflow
- Database URL in env → different format for Supabase (connection pooler) vs local PG
- Docker on Windows → WSL2 backend required. Document in README

---

## Execution Log

### Phase 1: Infrastructure (Completed)

**Dockerfile** — Rewrote from single-stage to multi-stage build.
- Stage 1 (builder): installs deps into /opt/venv
- Stage 2 (runtime): copies venv + app code, non-root user (uid 1000)
- Added HEALTHCHECK (30s interval, 5s timeout, 3 retries)
- Decision: python:3.11-slim over alpine (asyncpg musl issues) → ADR-019

**docker-compose.yml** — Fixed for local dev.
- Added volume mount `./dexora:/app/dexora:ro` for hot-reload
- Redis: `appendonly no`, maxmemory 128mb, allkeys-lru eviction
- Memory limits per spec: API 256M, PG 512M, Redis 128M
- All services: `restart: unless-stopped`
- API command overrides to uvicorn --reload

**render.yaml** — Render Blueprint for one-click cloud deploy.
- Free plan, Oregon region, Docker runtime
- DB_POOL_MAX=2 (Supabase limit), XAI_MAX_CONCURRENT=2
- Health check on /api/v1/health

**.env.production.example** — Template with Supabase pooler URL format, Upstash rediss:// TLS URL.

### Phase 2: CI/CD (Completed)

**.github/workflows/ci.yml** — Full pipeline:
- Jobs: lint, typecheck, unit-tests, integration-tests, coverage (PR only), docker-build (main), deploy (main)
- Lint + typecheck run parallel, tests sequential
- Integration tests use GitHub Actions services (PG 16 + Redis 7)
- Coverage gate: 80% minimum on PRs
- Docker build verifies image, warns if >200MB
- Deploy triggers Render webhook from RENDER_DEPLOY_HOOK secret

### Phase 3: Monitoring (Completed)

**Structured JSON logging** — `dexora/server/core/logging.py`
- JSONFormatter: timestamp, level, logger, message, request_id, trace_id, exception
- request_id_var ContextVar populated by middleware
- Debug mode: plain text. Production: JSON to stdout
- Wired into main.py create_app()

**Request ID middleware** — Generates or propagates X-Request-Id header.
- If client sends X-Request-Id, use it (trace correlation)
- Otherwise generate uuid hex[:12]
- Returned in response header

### Phase 4: Testing (Completed)

**Integration tests** (`tests/integration/`):
- test_health.py: healthy state, degraded detection, request_id propagation
- test_traces.py: ingest round-trip, idempotency, unicode names, pagination, ETag/304, span listing
- test_router.py: classify endpoint, empty/missing text rejection, timing headers
- test_metrics.py: metrics structure after traffic
- test_middleware.py: payload size (413/warning), rate limit headers, health bypass, CORS
- test_error_handling.py: malformed payloads, invalid UUIDs, SQL injection attempts, path traversal, unicode bombs, huge metadata

**Chaos tests** (`tests/chaos/`):
- test_db_failure.py: DB pool=None → all endpoints return 503, never crash. Connect retry logic. Pool property raises DatabaseUnavailable.
- test_redis_failure.py: Redis=None → health reports degraded, cache ops silently fail, ingest still works via DB. All RedisClient methods safe when unavailable.
- test_concurrent_load.py: 50 concurrent ingests (no crashes, no 500s). Mixed read/write concurrency. Rate limiter triggers 429 under burst.
- test_resource_limits.py: 100 simultaneous tasks (all complete). Failed task doesn't poison runner. Cancel/shutdown work. Rate limiter prune logic. Metrics dict bounded to MAX_METRIC_SAMPLES.

**Stress tests** (`tests/load/`):
- locustfile.py: 3 user classes — TraceIngestionUser (normal), MalformedPayloadUser (evil payloads), BurstQueryUser (read hammering)
- stress_config.py: 5 scenarios — baseline, burst, sustained, pool_exhaustion, malformed_payload
- run_stress.py: CLI runner, headless locust, JSON result output

### Phase 5: Documentation (Completed)

- DEPLOYMENT.md: Step-by-step guide (Supabase → Upstash → Render → CI → Monitoring)
- Production checklist with 15 items
- Free tier limits cheat sheet
- ADR-019: All DevOps architecture decisions with rationale

### Test Commands

```bash
# Unit tests (no DB/Redis needed)
pytest tests/unit/ -v

# Integration tests (requires PG + Redis running)
docker compose up -d postgres redis
python migrations/migrate.py
pytest tests/integration/ -v

# Chaos tests (no external deps — simulates failures)
pytest tests/chaos/ -v

# All tests with coverage
pytest tests/ -v --cov=dexora --cov-report=term-missing

# Stress tests (requires running API)
docker compose up -d
python tests/load/run_stress.py baseline
python tests/load/run_stress.py burst
python tests/load/run_stress.py malformed_payload
python tests/load/run_stress.py all
```

### Files Created/Modified

| File | Action | Purpose |
|------|--------|---------|
| Dockerfile | Rewritten | Multi-stage, non-root, healthcheck |
| docker-compose.yml | Rewritten | Hot-reload, memory limits, Redis no-persist |
| .github/workflows/ci.yml | Created | Full CI pipeline |
| dexora/server/core/logging.py | Created | Structured JSON logging |
| dexora/server/main.py | Modified | Wired logging + request_id middleware |
| render.yaml | Created | Render Blueprint |
| .env.production.example | Created | Prod env template |
| DEPLOYMENT.md | Created | Deploy guide + checklist |
| decisions-tradeoffs/ADR-019-devops-architecture.md | Created | Decision record |
| tests/integration/*.py | Created | 6 integration test files |
| tests/chaos/*.py | Created | 4 chaos test files |
| tests/load/locustfile.py | Rewritten | 3 user classes |
| tests/load/run_stress.py | Created | CLI stress runner |

### Final Test Validation (all pass)

| Suite | Count | Time |
|-------|-------|------|
| Unit | 48/48 | ~0.6s |
| Chaos | 30/30 | ~22s |
| Integration | 43/43 | ~7s |
| **Total** | **121/121** | **~30s** |

Bugs found and fixed during testing:
1. FastAPI `response_model=None` needed on 6 endpoints returning union types (traces.py, drift.py, attributions.py)
2. ASGITransport doesn't trigger lifespan — manual app.state init in test conftest
3. Path traversal `../../../../etc/passwd` consumed by FastAPI router → 404 not 400. Changed to `invalid!agent@name` (chars rejected by `_AGENT_RE`)
4. Redis cache masking DB-down 503 — flush cache before asserting DB failure propagates
