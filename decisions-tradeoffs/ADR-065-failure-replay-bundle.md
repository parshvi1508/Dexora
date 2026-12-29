# ADR-065: Failure Replay as a Serialized Bundle, Not a Live Re-Run

## Context
A trace with `status=failed` currently has no debugging path beyond reading
its stored spans in the dashboard. Reproducing a failure means someone
manually re-deriving what input caused it from `input_data` JSON scattered
across spans, in whatever order the UI happens to show them.

## Decision
Add `GET /traces/{trace_id}/replay` (`dexora/server/replay.py` +
`api/replay.py`), returning a deterministic **replay bundle**: spans ordered
by `started_at`, the first failing span's error pulled out, and the root
span(s)' `input_data` surfaced separately as `replay_inputs` — the exact
input a reference agent needs to reproduce the run. For `demo/run_agent.py`
traces, `replay_inputs[0].input_data` is literally `{"query": ...}`, the
argument `chain.invoke()` takes.

`demo/replay_trace.py` consumes the bundle and re-invokes
`demo.agent.build_chain(...).invoke(...)` with that exact query, then reports
whether the failure reproduced. The bundle itself has no dependency on
LangChain or any specific agent framework — only the script that *uses* it to
drive the demo agent does.

The query logic in `replay.py` intentionally duplicates (rather than imports)
the row-fetching already in `api/traces.py`, which another workstream is
actively changing for the trace-status bug. A few lines of duplication here
is cheaper than coupling a new, independent feature to code in flux.

## Rationale
- A serialized bundle is the right minimum bar (per the task spec): it works
  even when no reference agent is available, and is what a human debugging in
  a terminal actually wants first.
- Ordering by `(started_at, id)` makes replay deterministic given the same
  DB state — no reliance on insertion order or client-side timestamps.
- Keeping this read-only and separate from `api/traces.py` avoids merge
  conflicts with the concurrent status-bug fix there.

| Gain | Cost |
|------|------|
| Works without any live reference agent (bundle alone is useful) | Doesn't itself execute a replay — the demo script does |
| No coupling to `api/traces.py` mid-change | Minor query-logic duplication with `get_trace`/`list_spans` |
| Script is framework-agnostic at the bundle layer | Only genuinely replayable for agents whose root span input is self-sufficient (true for the RAG demo, not guaranteed for an arbitrary agent) |

## As merged
- The bundle is built from the trace that `GET /traces/{id}` returns, so there is no second query, and payloads in blob storage are included. The trace page has a download button.
- `demo/replay_trace.py` was not merged, because the demo it drives was removed.
