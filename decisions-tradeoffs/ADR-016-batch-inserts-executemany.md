# ADR-016: Batch Inserts via executemany

## Context
Trace ingestion includes N spans per trace. Individual INSERT per span = N round-trips to PG. executemany = 1 round-trip.

## Decision
asyncpg executemany for multi-span traces. Single INSERT for trace header.

## Layers
- **Trace**: Single INSERT with ON CONFLICT for idempotent upsert
- **Spans**: executemany with prepared args list, ON CONFLICT for upsert
- **Connection**: Single connection acquired once per batch via pool.acquire()

## Edge Cases
- 0 spans: skip executemany entirely, no empty batch
- 1000 spans: executemany handles large batches (asyncpg sends as pipeline)
- Partial failure: entire executemany is atomic per connection
- Duplicate span IDs: ON CONFLICT DO UPDATE handles idempotent retry

| Gain | Cost |
|------|------|
| 1 round-trip vs N for N spans | All-or-nothing span batch |
| ~10x faster for 10-span traces | Slightly larger query payload |
| Reduced connection hold time | No per-span error granularity |

## Space-Time Tradeoff
Individual INSERTs: N * (network RTT + parse + execute). executemany: 1 * (network RTT + N * execute). For N=10 spans, ~10ms vs ~100ms. Linear improvement.
