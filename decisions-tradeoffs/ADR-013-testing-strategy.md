# ADR-013: Testing Strategy (3-Tier)

**Status**: Holds, except for `tests/synthetic`, which ADR-073 removed.

## Context
Need confidence in correctness without heavy infrastructure. Free-tier constraints.

## Decision
3 tiers: unit (fast, no I/O), synthetic (agent simulation), load (Locust).

## Layers
- **Unit** (48 tests): Pure logic. Mocked DB/Redis. <2s total runtime.
- **Synthetic** (3 tests): 5 simulated agents with different strategies. Verify attribution accuracy patterns.
- **Load** (Locust): 50 concurrent users, 4 task types, configurable scenarios.

## Edge Cases
- No PG/Redis for unit tests: AsyncMock fixtures in conftest.py
- Flaky async tests: pytest-asyncio auto mode, deterministic assertions
- Load test without infra: stress_config.py with 5 scenario presets
- Coverage gaps: synthetic agents cover attribution accuracy, load covers throughput

| Gain | Cost |
|------|------|
| 51 tests in <1.5s | No integration tests (need PG/Redis) |
| Synthetic agents test XAI accuracy | Simulated, not real LLM calls |
| Load test presets | Requires running server for Locust |

## Test Commands
```bash
# Unit tests (no infra needed)
venv/Scripts/python -m pytest tests/unit/ -v

# Synthetic agent tests
venv/Scripts/python -m pytest tests/synthetic/ -v

# All tests with coverage
venv/Scripts/python -m pytest tests/ -v --cov=dexora --cov-report=term-missing

# Load test (requires running server)
venv/Scripts/python -m locust -f tests/load/locustfile.py --host=http://localhost:8000
```
