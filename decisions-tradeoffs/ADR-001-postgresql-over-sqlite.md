# ADR-001: PostgreSQL over SQLite

## Context
Primary database for trace/span storage. Need concurrent writes from async workers, JSONB for flexible payloads, free-tier deploy.

## Decision
PostgreSQL. No SQLite.

## Layers
- **Storage**: JSONB columns for input_data, output_data, metadata
- **Concurrency**: asyncpg pool (ADR-018)
- **Deploy**: Neon free plan (ADR-070)

## Edge Cases
- Pool exhaustion under burst: 429 + Retry-After header
- JSONB scan on list queries: never filter JSONB in list, index structured columns only
- Connection timeout: db_query_timeout=5s, no hung connections
- Storage limit of the free plan: `RETENTION_DAYS` deletes old traces

| Gain | Cost |
|------|------|
| Concurrent write safety | Requires PG service |
| JSONB flexibility | No strict structure at DB level |
| Free-tier deploy | Storage limit, and the database sleeps when idle |
