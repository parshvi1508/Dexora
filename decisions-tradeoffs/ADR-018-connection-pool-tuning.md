# ADR-018: Connection Pool Tuning (min=5, max=20)

## Context
The performance target is an asyncpg pool of min_size=5, max_size=20. Default was min=2, max=10. Free-tier PG typically allows 20-50 connections.

## Decision
Pool: min=5 (warm connections ready), max=20 (burst capacity), command_timeout=5.0s (no hung queries).

## Layers
- **Warm pool**: 5 connections always open, skip handshake for first 5 concurrent requests
- **Burst**: Up to 20 connections for peak load, then queue
- **Timeout**: 5s hard limit per query, prevents connection starvation
- **Health**: SELECT 1 health check, asyncpg auto-reconnects on failure

## Edge Cases
- Free plans: `render.yaml` sets min=1, max=5, so that idle connections do not keep Neon awake (ADR-070). The timeout is 10s there, because a sleeping database needs time to wake.
- Burst beyond 20: requests queue until connection available, command_timeout prevents deadlock
- Connection drop: asyncpg pool detects stale connections, creates new on next acquire
- Idle connections: PG kills idle connections after pg_timeout, pool reconnects transparently

| Gain | Cost |
|------|------|
| 5 warm connections = no cold start | 5 connections always held |
| 20 max = handle 100+ concurrent traces | Too many for small plans, see above |
| 5s timeout = no hung connections | Long queries killed |

## Space-Time Tradeoff
More connections = more PG memory per connection (~10MB each). 20 connections = ~200MB PG RAM. Within Docker 1024MB PG limit. Tradeoff: memory for latency.
