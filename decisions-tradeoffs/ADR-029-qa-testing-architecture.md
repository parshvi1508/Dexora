# ADR-029: QA & Testing Architecture

**Status**: Holds, except for Layer 4 (synthetic agents), which ADR-073 removed. `evals/` measures accuracy.

## Context
Dexora needs a testing strategy covering unit tests, integration tests (real PG+Redis), chaos/fault injection, synthetic agent evaluation, and load testing. Must work in CI (GitHub Actions free tier) and locally on Windows.

## Decision
Four-layer test pyramid + synthetic evaluation harness + standalone fault injection.

## Rationale

### Layer 1: Unit tests (`tests/unit/`)
- Fast, no external deps. Mock DB/Redis at boundary.
- SDK tests in `tests/unit/test_sdk/` subdirectory — matches SDK's separate concern.

### Layer 2: Integration tests (`tests/integration/`)
- Real PG + Redis via `ASGITransport` (httpx). No Docker required during test run.
- Migrations applied once per session, tables cleaned between tests.
- Dedicated `docker-compose.test.yml` with tmpfs PG (RAM-based, ephemeral, fast).

### Layer 3: Chaos tests (`tests/chaos/`)
- In-process fault injection: set `app.state.db._pool = None`, flush Redis cache, spawn concurrent requests.
- No Docker manipulation needed — runs in CI without DinD.
- Separate `tests/fault/inject.py` for Docker-based fault injection (manual runs).

### Layer 4: Synthetic evaluation (`tests/synthetic/`)
- 5 deterministic agents with known attribution ground truth.
- Evaluation harness runs N iterations, measures attribution accuracy.
- 20 runs in CI (speed), 100 for manual deep evaluation.

### Load tests (`tests/load/`)
- Locust with 3 user classes: normal, malformed, burst.
- Two config files: `stress_config.py` (general) and `ml_stress_config.py` (ML pipelines).
- Headless runner with JSON output for CI artifact upload.

## Tradeoffs

| Decision | Chosen | Alternative | Why |
|----------|--------|-------------|-----|
| Chaos: pytest vs standalone | Both | One approach | Pytest runs in CI without Docker; inject.py for manual Docker-based testing |
| Fault injection: Docker stop vs tc/toxiproxy | Docker stop/start | Network-level injection | Simpler, deterministic, works on all Docker platforms |
| Synthetic: 20 runs in CI | 20 | Always 100 | CI must finish <10min. Manual can use `--runs 100` |
| Test PG: tmpfs vs volume | tmpfs | Named volume | Ephemeral tests = no cleanup needed, faster |
| Test Redis: no password | No auth | Match prod config | Test simplicity; production compose uses auth |
| CI stress: workflow_dispatch | Manual trigger | Every push | Stress tests too slow for every push; manual or scheduled only |
