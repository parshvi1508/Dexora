# ADR-008: No TimescaleDB

## Context
Blueprint suggested TimescaleDB for time-series trace data. Adds extension dependency and complexity.

## Decision
Plain PostgreSQL with B-tree index on started_at DESC. No TimescaleDB.

## Layers
- **Index**: (started_at DESC, id DESC) for cursor pagination
- **Partition**: Not needed at <100K traces (free-tier scale)
- **Query**: Cursor-based pagination avoids full-table scans

## Edge Cases
- Growth beyond 1M traces: add table partitioning by month (plain PG feature)
- Time-range queries: B-tree index sufficient up to ~10M rows
- Works on any Postgres host. Production is Neon (ADR-070)

| Gain | Cost |
|------|------|
| No extension dependency | No hypertables for auto-partitioning |
| Works on any PG host | Manual partitioning if scale demands |
| Simpler operations | No continuous aggregates |

## Space-Time Tradeoff
TimescaleDB would add operational complexity for marginal query improvement at current scale. B-tree index: O(log n) lookup, sufficient for target 10K rows/query.
