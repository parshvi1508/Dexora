# ADR-002: Redis Pub/Sub over Celery

## Context
Need real-time trace event broadcasting to dashboard WebSocket clients. Celery adds broker complexity + worker processes.

## Decision
Redis pub/sub for event broadcasting. No Celery.

## Layers
- **Transport**: Redis PUBLISH/SUBSCRIBE on `trace:new` channel
- **Consumer**: Each WebSocket client subscribes independently
- **Failover**: Dead-letter queue (RPUSH) for failed deliveries
- **Cache**: Same Redis instance for trace cache (30s TTL) and attribution cache (1hr TTL)

## Edge Cases
- Redis down: API serves from PG, no cache, no crash, SDK ring buffer holds
- >50 WS clients: backpressure (drop oldest undelivered per client)
- Upstash free 256MB: short TTLs + allkeys-lru eviction
- Message ordering: Redis PUBLISH is ordered per channel

| Gain | Cost |
|------|------|
| No extra service (Redis already needed for cache) | At-most-once delivery |
| Sub-5ms broadcast latency | No persistent message queue |
| Zero config vs Celery broker | No automatic retry on pub/sub |
