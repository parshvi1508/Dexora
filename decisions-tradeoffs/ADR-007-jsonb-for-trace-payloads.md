# ADR-007: JSONB for Trace Payloads

## Context
Trace input_data, output_data, metadata vary per agent. Fixed schema would require constant migrations.

## Decision
JSONB columns for flexible payloads. Structured columns (agent_name, status, timestamps) for filtering.

## Layers
- **Write**: orjson.dumps() for 5-10x faster serialization before INSERT
- **Read**: orjson.loads() for JSONB strings returned by asyncpg
- **Index**: B-tree on structured columns only, never GIN on JSONB (write amplification)
- **Filter**: JSONB never in WHERE clause for list queries, only on detail endpoints

## Edge Cases
- 1MB payload: max size enforced at API level, prevents OOM
- Null JSONB: handled with fallback to empty dict {}
- Nested JSONB: no depth limit, but no deep queries either
- Mixed types in JSONB: orjson handles all Python types via default=str

| Gain | Cost |
|------|------|
| Zero schema changes for new agent types | No DB-level structure enforcement |
| orjson: 5-10x faster than json.dumps | Larger storage per row |
| Flexible metadata | No JSONB indexing (by design) |
