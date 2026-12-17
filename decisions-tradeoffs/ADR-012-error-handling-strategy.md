# ADR-012: Error Handling Strategy

## Context
Production system. Errors must not crash server, leak stack traces, or corrupt data.

## Decision
Layered error handling: API boundary validation, global exception handler, SDK failure isolation.

## Layers
- **API boundary**: Pydantic validation on request models (400 for invalid input)
- **Global handler**: catch-all returns 500 with generic message, logs full traceback
- **DB errors**: command_timeout=5s, pool exhaustion returns 429
- **SDK**: all internal exceptions caught, never crashes user code
- **Tasks**: failed tasks logged, status set to "failed", error message stored

## Edge Cases

| Scenario | Handling |
|----------|----------|
| Malformed JSON payload | Pydantic 422 |
| DB connection timeout | 504 after 5s |
| Redis unavailable | Graceful degradation, serve from PG |
| Invalid agent name | Regex validation, 400 |
| Trace payload >1MB | Request size limit at reverse proxy |
| Concurrent attribution flood | Semaphore(5) bounds parallel computation |
| WebSocket disconnect | ConnectionManager removes dead connections |
| Task cancellation | Handle cancellation, set status=failed |
