# ADR-001: PostgreSQL over SQLite

## Context
Primary database for trace/span storage. Need concurrent writes from async workers, JSONB for flexible payloads, free-tier deploy.

## Decision
PostgreSQL. No SQLite.

## Layers
- **Storage**: JSONB columns for input_data, output_data, metadata
- **Concurrency**: asyncpg pool (min=5, max=20) handles 100+ concurrent traces
- **Deploy**: Supabase free tier (500MB), sufficient for dev/portfolio

## Edge Cases
- Pool exhaustion under burst: 429 + Retry-After header
- JSONB scan on list queries: never filter JSONB in list, index structured columns only
- Connection timeout: db_query_timeout=5s, no hung connections
- 500MB limit: cursor pagination prevents full-table scans

| Gain | Cost |
|------|------|
| Concurrent write safety | Requires PG service |
| JSONB flexibility | No strict structure at DB level |
| Free-tier deploy | 500MB storage limit |
