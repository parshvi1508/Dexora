# ADR-003: asyncio over Celery Workers

## Context
Background tasks: attribution computation, baseline calculation, drift checks. Celery = separate worker processes = more RAM.

## Decision
asyncio.create_task with TaskRunner class. No Celery.

## Layers
- **Execution**: TaskRunner wraps asyncio tasks with status tracking
- **Retry**: Decorator with exponential backoff (configurable retries, backoff multiplier)
- **Cancellation**: Task handles cancellable, shutdown with timeout
- **Isolation**: Each task runs in its own coroutine, failures don't cascade

## Edge Cases
- Task exceeds timeout: asyncio.wait with timeout, then cancel pending
- OOM from too many tasks: TaskRunner.active_count exposed for monitoring
- Event loop blocking: all I/O is async, CPU-bound work bounded by semaphore
- Crash recovery: tasks are ephemeral, re-trigger via API

| Gain | Cost |
|------|------|
| Single process, <256MB RSS | No persistent task queue |
| No broker dependency | Tasks lost on process restart |
| Sub-ms task submission | No distributed task execution |
