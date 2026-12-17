# ADR-025: contextvars over Thread-Local for Span Context

## Context
Nested @trace calls need parent-child relationship. Thread-local breaks with asyncio. Global state breaks with concurrent traces.

## Decision
Python `contextvars.ContextVar` for span context propagation.

## Rationale
- Works with both asyncio and threading natively
- Each task/coroutine gets isolated context automatically
- Python 3.7+ only — acceptable (spec baseline)
- Thread pool executor: contextvars copied to threads automatically (Python 3.12+)

| Gain | Cost |
|------|------|
| Async-safe + thread-safe | Python 3.7+ only |
| No global state, no locks | Manual copy needed for thread pools on <3.12 |
| Zero overhead — C-level implementation | Slightly less familiar API than threading.local |
