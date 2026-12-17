# ADR-028: Batch Emission over Single-Trace Emission

## Context
SDK can emit each trace individually (immediate visibility) or batch (efficient).

## Decision
Batch emit: flush every 1s or 10 traces, whichever first. Explicit flush() and atexit handler for edges.

## Flush Triggers
1. Buffer reaches flush_threshold (10 traces default)
2. flush_interval timer (1.0s default)
3. User calls `client.flush()` explicitly
4. Process exit (atexit handler)

| Gain | Cost |
|------|------|
| Fewer HTTP calls, amortized overhead | Up to 1s delay before trace in dashboard |
| Reduced connection churn | Batch failure = all traces re-buffered |
| Configurable thresholds | atexit best-effort only (no guarantee on SIGKILL) |
