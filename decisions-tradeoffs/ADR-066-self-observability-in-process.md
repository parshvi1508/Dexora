# ADR-066: In-Process Self-Observability, Not Redis-Backed

## Context
`GET /api/v1/health` reports up/down for DB and Redis; `GET /api/v1/metrics`
reports request-latency percentiles. Neither reports ingestion throughput,
DLQ depth, or DB pool occupancy — the numbers an operator needs to tell
"ingestion stalled" from "ingestion is just slow" apart, and distinct from
the customer-facing trace/span data under `/traces`, `/attribution`, `/drift`.

## Decision
Add `GET /api/v1/observability` (`api/observability.py`), aggregating:
ingestion rate (new `core/selfmetrics.py`), DLQ depth (reads
`pipeline.DLQ_KEY`, same pattern `api/admin.py` already uses), DB pool stats
(new `DatabasePool.pool_stats()`), Redis connectivity, active background
tasks, and the existing request-latency table from `main.py`.

`IngestionMeter` (`core/selfmetrics.py`) is a process-local, lock-protected
sliding window — not Redis-backed. The one call site that feeds it
(`api/traces.py::ingest_trace`) gets exactly two added lines (one import, one
`record_ingest(...)` call) specifically to stay inside the "trivial,
isolated instrumentation hook" boundary while another workstream is actively
changing that file's status-handling logic.

## Rationale
- Process-local matches this project's current single-process deployment
  target (see `decisions-tradeoffs/`); a multi-worker deployment would need
  this moved into Redis, the same way DLQ depth already lives there rather
  than in a Python list.
- Reusing `pipeline.DLQ_KEY` and `main.py`'s `request_metrics` dict rather
  than re-deriving them avoids duplicate, possibly-divergent counters.
- Keeping this endpoint separate from `/metrics` means the customer-facing
  request-latency endpoint doesn't grow internal-only fields over time.

| Gain | Cost |
|------|------|
| Near-zero overhead (in-memory, no extra I/O) | Resets on process restart; not meaningful behind multiple workers |
| No new infra dependency | Doesn't survive a crash — can't diagnose what happened just before one |
| Minimal, isolated touch to the actively-changing `api/traces.py` | Depends on `pipeline.DLQ_KEY` staying a Redis list key (already an existing coupling via `api/admin.py`) |

## As merged
Operator only, because the numbers cover every tenant. The Health page shows them. `/metrics` and this endpoint share one latency function.
