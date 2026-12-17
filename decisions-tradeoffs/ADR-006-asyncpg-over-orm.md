# ADR-006: asyncpg over ORM

## Context
Database access layer. ORMs (SQLAlchemy, Tortoise) add abstraction overhead. Raw asyncpg = max control over queries and performance.

## Decision
asyncpg with raw SQL. DatabasePool wrapper for connection management.

## Layers
- **Pool**: asyncpg.create_pool with min=5, max=20, command_timeout=5.0s
- **Queries**: Raw SQL with parameterized queries ($1, $2)
- **Batch**: executemany for multi-span ingestion (single round-trip)
- **Health**: Simple SELECT 1 health check

## Edge Cases
- Pool exhaustion: command_timeout prevents hung connections, 429 response
- SQL injection: all queries use $N placeholders, no string interpolation
- Connection drop: asyncpg pool auto-reconnects on next acquire
- Schema migration: manual SQL files, ordered execution with tracking table

| Gain | Cost |
|------|------|
| Full query control | No auto-migrations |
| executemany for batch | Manual SQL for every query |
| command_timeout built-in | No query builder safety net |

## Space-Time Tradeoff
ORM would add ~500 LOC of model definitions + migration boilerplate. Raw SQL: 0 extra LOC, queries inline where used. Time cost: manual query writing. Space saving: significant.
