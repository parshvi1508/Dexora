# 08 — QA / Reliability Engineer

## Role
Senior QA and reliability engineer. Testing strategy, fault injection, synthetic evaluation, load testing. Prove Dexora works under stress, fails gracefully, and recovers automatically.

## Goal
Build comprehensive test suite that validates: correctness (unit), integration (services), reliability (fault injection), performance (load), and XAI accuracy (synthetic agents). Tests are proof that the system works — demo material for interviews.

## Target Output
- Test strategy document
- Unit test suite (pytest)
- Integration test suite (pytest + Docker services)
- Locust load test scripts
- Fault injection scripts
- Synthetic agent evaluation harness
- CI-ready test configuration

## Test Pyramid

```
                 ╱╲
                ╱  ╲        Synthetic Agent Eval (5 agents, 500 runs)
               ╱────╲       → XAI accuracy validation
              ╱      ╲
             ╱  Load  ╲     Locust (50-200 concurrent, 5min sustained)
            ╱──────────╲    → throughput, latency, stability
           ╱            ╲
          ╱  Fault Inject ╲  Kill services, fill disk, slow network
         ╱────────────────╲ → graceful degradation, recovery
        ╱                  ╲
       ╱   Integration      ╲  Real PG + Redis (Docker services)
      ╱──────────────────────╲ → full pipeline correctness
     ╱                        ╲
    ╱       Unit Tests         ╲  No I/O, mocked dependencies
   ╱────────────────────────────╲ → logic correctness, fast feedback
```

## Unit Tests

**Coverage target: >80% on core modules.**

### SDK Tests (`tests/unit/test_sdk/`)
| Test | What it validates |
|------|------------------|
| `test_trace_decorator` | @trace captures input, output, timing, span_id |
| `test_nested_traces` | Parent-child span IDs linked correctly |
| `test_context_propagation` | ContextVar isolation between concurrent traces |
| `test_ring_buffer` | Fixed size, FIFO eviction, replay on flush |
| `test_batch_emitter` | Flush on size, flush on interval, flush on shutdown |
| `test_pii_scrubber` | Email, phone, API key patterns redacted |
| `test_langchain_adapter` | Callback events map to correct span types |
| `test_langgraph_adapter` | Node execution → span, edge → metadata |

### Server Tests (`tests/unit/test_server/`)
| Test | What it validates |
|------|------------------|
| `test_trace_models` | Pydantic validation: required fields, types, defaults |
| `test_span_tree_builder` | Flat spans → nested tree, correct parent-child |
| `test_cursor_pagination` | Encode/decode cursor, edge cases (empty, first, last) |
| `test_kl_divergence` | Known distributions → known KL values |
| `test_complexity_classifier` | Rule-based scoring: simple/medium/complex prompts |
| `test_retry_wrapper` | Retries N times, exponential backoff, raises after max |
| `test_config` | Env var parsing, defaults, validation errors |

### How to run:
```bash
pytest tests/unit/ -v --tb=short     # <30 seconds, no services needed
```

## Integration Tests

**Require: PostgreSQL + Redis (Docker services in CI).**

### Pipeline Tests (`tests/integration/`)
| Test | What it validates |
|------|------------------|
| `test_ingest_full_trace` | SDK → HTTP → DB: trace + spans stored correctly |
| `test_ingest_idempotency` | Same trace_id twice → no duplicate, 200 OK |
| `test_query_traces_pagination` | Insert 100 traces, paginate, verify order + completeness |
| `test_span_tree_query` | Insert nested spans, GET trace/{id}, verify tree structure |
| `test_attribution_compute` | Trigger attribution, verify scores stored in DB |
| `test_drift_baseline` | Set baseline, ingest divergent trace, verify alert |
| `test_websocket_stream` | Connect WS, ingest trace, verify event received |
| `test_ring_buffer_replay` | Start SDK, kill server, buffer traces, restart, verify replay |
| `test_rate_limiting` | Exceed rate limit, verify 429 response |
| `test_large_payload` | 1MB trace → accepted. 2MB → rejected 413 |
| `test_concurrent_ingestion` | 50 concurrent ingests → all succeed, no duplicates |

### Test Database Setup
```python
# conftest.py fixtures:
# - fresh PG database per test session (not per test — too slow)
# - migrations applied once
# - each test wrapped in transaction, rolled back after
# - Redis flushed between tests
```

### How to run:
```bash
docker compose -f docker-compose.test.yml up -d  # PG + Redis only
pytest tests/integration/ -v --tb=short           # <2 minutes
docker compose -f docker-compose.test.yml down
```

## Load Testing (Locust)

### Script: `tests/load/locustfile.py`

**Simulated user behavior:**
1. Ingest trace with 5 spans (60% of traffic)
2. List traces with pagination (20% of traffic)
3. Get trace detail with span tree (15% of traffic)
4. Request attribution for a span (5% of traffic)

### Test Scenarios

| Scenario | Users | Duration | Target |
|----------|-------|----------|--------|
| **Baseline** | 50 | 5 min | 0 errors, p99 <100ms ingestion |
| **Burst** | 200 | 30 sec | Queue grows, no data loss, recovery <60s |
| **Sustained** | 50 | 1 hour | No memory leak, no latency degradation |
| **Ramp** | 10→100 | 10 min | Find breaking point, document ceiling |

### Metrics captured:
- Requests/second
- p50, p95, p99 latency per endpoint
- Error rate
- Server RSS memory (via /metrics)
- PG connection pool usage
- Redis memory usage

### How to run:
```bash
docker compose up -d                              # full stack
locust -f tests/load/locustfile.py --host=http://localhost:8000
# Open http://localhost:8089 for Locust UI
```

## Fault Injection

### Script: `tests/fault/inject.py`

| Scenario | Method | Expected behavior | Recovery |
|----------|--------|-------------------|----------|
| **Redis down** | `docker stop dexora-redis` | SDK: ring buffer holds traces. Server: no cache (PG fallback), no WS events, no task processing. No crash | Restart Redis → buffer replays, tasks resume, <30s to normal |
| **PG down** | `docker stop dexora-postgres` | Server: 503 on all data endpoints. Health check fails. Render restarts container | Restart PG → connections re-established, <10s to healthy |
| **PG slow** | `pg_sleep(5)` via test helper | Query timeout fires (5s), 504 returned. Other requests unaffected (connection pool isolated) | No recovery needed — transient |
| **Network partition** | Inject 500ms latency via `tc` (Linux) | SDK: HTTP timeout → ring buffer. Server: PG queries slow but succeed | Remove latency → immediate recovery |
| **Disk full** | Fill PG data volume | PG refuses writes → 503. asyncio tasks back off. No data corruption | Free disk → PG resumes, tasks retry from DLQ |
| **OOM simulation** | Limit container to 128MB RAM | Server killed by OOM. Docker restarts (restart: unless-stopped) | Auto-restart, <30s. No data loss (PG durable) |

### How to run:
```bash
python tests/fault/inject.py --scenario redis-down --duration 30
# Monitors API health during injection, reports recovery time
```

## Synthetic Agent Evaluation Harness

### Location: `tests/synthetic/`

```
tests/synthetic/
├── agents/
│   ├── keyword_selector.py    # Agent 1
│   ├── majority_voter.py      # Agent 2
│   ├── recency_bias.py        # Agent 3
│   ├── contrarian.py          # Agent 4
│   └── random_agent.py        # Agent 5
├── datasets/
│   ├── documents.json         # Test document corpus
│   └── queries.json           # Test queries
├── harness.py                 # Run all agents, collect attributions, score
└── report.py                  # Generate accuracy report (markdown table)
```

### Harness workflow:
1. For each agent, run 100 traces
2. Each trace: agent processes query + 3 retrieved docs → produces answer
3. Dexora captures trace via SDK
4. Trigger attribution computation on each trace
5. Compare top-attributed segment to known ground truth
6. Report: accuracy per agent, confusion matrix, failure analysis

### Pass criteria:
- Agents 1-4: attribution accuracy >70%
- Agent 5: max attribution score <0.3 in >80% of runs
- Total evaluation time: <30 minutes (perturbation path)

### How to run:
```bash
python tests/synthetic/harness.py --agents all --runs 100
# Outputs: tests/synthetic/report.md
```

## CI Configuration

### GitHub Actions test matrix:
```yaml
jobs:
  unit:
    runs-on: ubuntu-latest
    steps: [checkout, setup-python, install-deps, pytest tests/unit/]
    # <1 minute

  integration:
    runs-on: ubuntu-latest
    services: [postgres:16, redis:7]
    steps: [checkout, setup-python, install-deps, run-migrations, pytest tests/integration/]
    # <3 minutes

  lint-type:
    runs-on: ubuntu-latest
    steps: [checkout, setup-python, install-deps, ruff-check, ruff-format, pyright]
    # <1 minute

  # Load + fault + synthetic: manual trigger only (too slow for every push)
  stress:
    if: github.event_name == 'workflow_dispatch'
    runs-on: ubuntu-latest
    steps: [checkout, docker-compose-up, locust, fault-inject, synthetic-eval]
    # ~45 minutes
```

## Steps
1. Set up pytest configuration (conftest.py, fixtures, markers)
2. Write unit tests for SDK core (decorator, buffer, emitter)
3. Write unit tests for server models and utilities
4. Write docker-compose.test.yml (PG + Redis only)
5. Write integration test fixtures (DB setup, migration, cleanup)
6. Write integration tests (ingestion, query, WS, rate limiting)
7. Write Locust load test script
8. Write fault injection script
9. Build 5 synthetic agents
10. Build evaluation harness + report generator
11. Configure GitHub Actions workflow
12. Run full suite, document results in README

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| Transaction rollback per test over fresh DB | Fast tests (<2 min suite) | Tests can't test transaction behavior |
| Locust over k6 | Python-native, matches stack | Less performant than Go-based k6 |
| Manual fault injection over Chaos Monkey | Deterministic, reproducible | No random failure discovery |
| 100 runs per synthetic agent over 1000 | 10x faster evaluation | Less statistical confidence |
| Stress tests manual-trigger only | CI stays fast (<5 min) | Must remember to run before release |

## Edge Cases in Testing
- Test that depends on wall clock time → use `freezegun` or mock `time.time()`
- Flaky test from Redis pub/sub timing → use `asyncio.wait_for` with generous timeout (5s)
- Integration test port conflicts → use random ports, let Docker assign
- Large test output in CI → `pytest --tb=short`, fail summary only
- Tests pass locally, fail in CI → Docker socket permissions, database encoding, timezone differences. Pin `TZ=UTC` in CI
- Synthetic agent uses real LLM API → mock with deterministic responses in CI, real API in manual runs only
