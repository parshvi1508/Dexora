# ADR-063: Redis Streams for Trace Processor Dispatch

## Context
[[ADR-002]] chose Redis pub/sub for `trace:new` event delivery: zero config, sub-5ms
broadcast, at-most-once. That was fine for WebSocket dashboard clients (a dropped
live update is cosmetic), but the same channel also drove the background trace
processor (`pipeline.subscribe_and_process`), which dispatches attribution ([[ADR-004]])
and drift checks ([[ADR-023]]). Pub/sub has no persistence and no ack: a message
published while the worker process is down, crashed, or mid-restart is gone
forever. The existing DLQ ([[ADR-026]]) only catches failures *during* processing —
it never sees a message that nothing was subscribed to receive. [[ADR-003]]'s asyncio
single-process model made this worse: "tasks lost on process restart" was an
accepted tradeoff for *compute* tasks, but trace dispatch itself was silently
inheriting the same loss characteristic, which was never the intent.

## Decision
Split the one channel into two transports by what it's for:
- **WebSocket broadcast** (dashboard "live" view): unchanged plain pub/sub on
  `trace:new`, `attribution:ready`, `drift:alert`. At-most-once is acceptable here —
  this supersedes only the worker-dispatch half of ADR-002's premise, not the
  broadcast half.
- **Worker dispatch** (attribution + drift): a new Redis Stream
  `dexora:stream:trace:new` with a consumer group (`dexora:trace-processors`).
  The ingest endpoint (`api/traces.py::ingest_trace`) writes to both: `XADD` for
  durability, `PUBLISH` for the live UI.

## Layers
- **Transport**: `XADD` on ingest; `XREADGROUP ... STREAMS ... >` in the worker loop
  (`pipeline.subscribe_and_process`), `XACK` after each entry is handled.
- **Recovery**: on worker startup, `XAUTOCLAIM` (min-idle 0) drains the group's
  entire pending-entries list before normal consumption resumes, so entries left
  unacked by a crashed prior consumer are reprocessed rather than orphaned.
- **Concurrency**: an `asyncio.Semaphore` (`settings.pipeline_max_concurrent`, default
  10) bounds how many `_process_trace` calls run at once; each stream entry still
  gets its own `asyncio.Task`, so reads aren't blocked waiting for processing to
  finish, only the actual work is capped.
- **Failure**: per-item retry/backoff (`_with_retry`) and the DLQ push logic are
  unchanged. An entry whose dispatch raises outside that (e.g. a bad payload) is
  pushed to the DLQ as `trace_dispatch` and still `XACK`'d — redelivery is not
  infinite for poison messages.

## Edge Cases
- Startup recovery claims pending entries with `min_idle_ms=0`, i.e. regardless of
  age. This is only safe because exactly one consumer process runs per deployment
  (ADR-003's single-process model) — a second *live* consumer's in-flight entries
  would also be unidle and could be stolen. A real multi-consumer HA setup would
  need a nonzero idle threshold instead of claim-everything-on-boot.
  Boot-time full claim is an infrequent, non-hot-path.
- Stream is unbounded (no `MAXLEN` trim) for now; DLQ purge already runs hourly, and
  stream entries are acked promptly, so the PEL and stream length both stay small
  in practice. Revisit with `XADD MAXLEN ~` if retention becomes a problem (same
  free-tier memory pressure noted in ADR-002).
- `XGROUP CREATE ... MKSTREAM` on every worker start is idempotent (`BUSYGROUP` is
  caught and ignored), so first-boot and warm-restart take the same code path.

| Gain | Cost |
|------|------|
| Durable dispatch: a message survives worker crash/restart | A second stream key + consumer group to operate, alongside the existing pub/sub channels |
| Bounded bulk-claim recovery on boot, no manual replay needed | Boot-time full-PEL claim is only correct for a single active consumer |
| Concurrency is now explicit and capped, not implicitly serial | One more setting (`pipeline_max_concurrent`) to tune under load |
| WS/live-UI path untouched — no regression risk there | Ingest now does two Redis writes instead of one per trace |

## As merged
- Pending entries are taken over after 15 idle minutes, checked every minute, not all at boot. Boot-time takeover would steal the running work of a second replica.
- An entry is acknowledged after it was handled, never on shutdown, so a deploy loses nothing.
- The worker reads only what it can process now. The stream is trimmed to about 10,000 entries.
- Without Redis, or when the write fails, the trace is processed in the API process. The free setup has no Redis, and there the feature used to do nothing.
