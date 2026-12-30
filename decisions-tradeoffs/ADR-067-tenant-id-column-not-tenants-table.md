# ADR-067: tenant_id Column over Separate Tenants Table

> **Update (30 December 2026)**: people can sign in with GitHub and get a tenant of their own (ADR-069). The `tenant_id` column is still the only isolation.

## Context
Dexora had zero tenant/customer concept: `api_keys`, `traces`, `spans` carried no
owner column, so `list_traces`/`get_trace`/`list_spans` and the `/ws/traces`
broadcast returned every row and every event to every valid API key regardless
of who ingested it. First real multi-tenant bug found in review: key A could
read key B's traces.

## Decision
Add a plain `tenant_id TEXT` column to `api_keys`, `traces`, and `spans`
(migration 005) instead of a normalized `tenants` table with a foreign key.
`tenant_id` is an opaque string assigned to an API key at creation time (no
endpoint exists yet to create keys outside direct DB inserts — same gap as
before this ADR); every row written by `ingest_trace` inherits the tenant of
the authenticated key, and every read path filters on it.

## Layers
- **api_keys.tenant_id**: set once per key, immutable after creation.
- **traces.tenant_id / spans.tenant_id**: copied from `AuthContext.tenant_id`
  at ingest time, not trusted from the request payload (a client cannot spoof
  another tenant by putting `tenant_id` in the JSON body — there is no such
  field in `TraceIngest`).
- **dexora/server/core/auth.py**: `verify_api_key` now returns an `AuthContext`
  (scope + tenant_id + key_id) instead of a bare scope string, so every
  dependency-injected handler can filter by it.
- **WS**: `ConnectionManager` tracks `tenant_id` per connection; `broadcast`
  only fans a `trace:new` event out to connections whose tenant matches the
  event's `tenant_id`.

## Edge Cases
- Existing rows before this migration: backfilled to `'default'` via the
  column's `DEFAULT 'default'`, so pre-migration single-tenant deployments
  keep working unmodified as one implicit tenant.
- `attribution:ready` / `drift:alert` events (published by `pipeline.py` /
  `xai.py` / `drift.py`, out of scope for this change) do not yet carry a
  `tenant_id`. `ConnectionManager.broadcast` fans those out to all connections
  unfiltered, same as before — tenant isolation here currently only covers
  `trace:new`. Follow-up: thread `tenant_id` through those modules' payloads
  too.
- No admin endpoint creates tenant-scoped keys yet; provisioning is still a
  manual `INSERT INTO api_keys (..., tenant_id) VALUES (...)`.

| Gain | Cost |
|------|------|
| One migration, one column, three tables | No referential integrity on tenant_id (no tenants table to reference) |
| Matches the project's "PG+Redis only, no premature normalization" direction | Can't attach per-tenant metadata (name, plan, limits) without another migration later |
| Trivial to filter (`WHERE tenant_id=$1`), index-friendly | Typos in tenant_id are not caught at the DB level |

## Space-Time Tradeoff
A `tenants` table buys referential integrity and room for per-tenant metadata,
at the cost of a join on every read path and a second table to keep in sync.
At this stage (no billing, no per-tenant settings, a handful of tenants) a
bare column is the smaller change that closes the actual leak; promote to a
real table if tenant metadata grows.

## As merged
- `hallucination_checks`, `drift_baselines` and `drift_alerts` have the column too, and every endpoint, cache key and event filters on it. An event without a tenant reaches nobody.
- Keys for a tenant are made with `dexora create-key --tenant NAME`.
- Admin keys of `default` are the operator: metrics, observability and the dead-letter queue.
