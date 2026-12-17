# ADR-026: Redis LIST for Dead-Letter Queue

## Context
Failed async tasks (attribution, drift) need to be stored for later retry. Options: dedicated queue service (RabbitMQ, SQS), PG table, Redis LIST.

## Decision
Redis LIST at key `dexora:dlq`. JSON-encoded entries with task_type, payload, error, attempts, last_attempt_at.

## Rationale
- No extra service — Redis already in stack
- RPUSH/LPOP = O(1) enqueue/dequeue
- Admin endpoints for list/retry/purge
- 7-day auto-purge via background sweep

| Gain | Cost |
|------|------|
| No new infrastructure | No priority, FIFO only |
| O(1) operations | Lost if Redis crashes without persistence |
| Simple admin API | No built-in visibility (custom endpoints needed) |
