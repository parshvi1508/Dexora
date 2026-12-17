# ADR-005: OTel-Compatible, Not Dependent

## Context
OpenTelemetry is industry standard for tracing. Full OTel SDK adds weight (100+ MB, complex config). We need trace/span format compatibility without the dependency.

## Decision
OTel-compatible field names (trace_id, span_id, parent_span_id, started_at, ended_at) without importing opentelemetry packages.

## Layers
- **Schema**: trace_id/span_id as UUID, parent_span_id for tree, timestamps ISO 8601
- **SDK**: @trace decorator propagates context via contextvars (same mechanism as OTel)
- **Export**: Trace format maps 1:1 to OTel spans for future bridge

## Edge Cases
- OTel collector integration: add export adapter later, schema already compatible
- Mixed tracing: Dexora spans can coexist with OTel spans via trace_id linking
- Clock skew: server_received_at timestamp for ordering, SDK timestamps for duration

| Gain | Cost |
|------|------|
| Zero-dep tracing (<1ms overhead) | No OTel ecosystem plugins |
| Lightweight SDK (568 LOC) | Manual span propagation |
| Future OTel bridge possible | Custom dashboard needed |
