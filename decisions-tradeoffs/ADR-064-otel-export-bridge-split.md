# ADR-064: Split OTel Compatibility into a Zero-Dep Export Path and an Optional Bridge

## Context
ADR-005 commits to "OTel-compatible, not dependent": the schema already matches
OTel's field names, with an export adapter promised "later." Implementing that
adapter raises the same tension ADR-005 already flagged — a useful OTel
integration wants the real `opentelemetry-sdk` (SpanProcessor interfaces,
`ReadableSpan`, id formatting helpers), but core tracing (`dexora/sdk/core.py`)
must stay free of it.

## Decision
Split the adapter into two independent modules under `dexora/sdk/adapters/`:
- `otel_export.py` — pure stdlib. Converts Dexora span/trace dicts into
  OTLP/JSON (`ExportTraceServiceRequest`) shape, postable to a real collector's
  `otlphttp` receiver. No third-party import, so it works even where
  `opentelemetry-sdk` isn't installed — same promise ADR-005 makes for core.
- `otel_bridge.py` — hard-imports `opentelemetry-sdk` (new `otel` extra), same
  pattern as `adapters/langchain.py` hard-importing `langchain_core`. Provides
  `DexoraSpanProcessor`, which forwards real OTel spans into a `DexoraClient`,
  correlated by trace id (both use the same 32-hex-char format already).

Dexora span/trace ids are full 128-bit UUIDs; OTel span ids are 64-bit. The
export path truncates to the low 16 hex chars (documented, accepted collision
risk at Dexora's volumes); the bridge path zero-pads a 16-hex OTel id up to a
32-hex UUID so it still validates against `SpanCreate.id: UUID` if it flows
through normal ingestion.

## Verification
A subprocess-based test (`tests/unit/test_sdk/test_adr005_compliance.py`)
imports `dexora.sdk` and asserts `opentelemetry` never lands in `sys.modules`,
so this constraint is checked by CI, not just by convention.

| Gain | Cost |
|------|------|
| OTLP export works with zero extra install | Two files instead of one adapter |
| Core SDK still has no OTel dependency (machine-checked) | Span id truncation loses global uniqueness guarantee on export |
| Real round-trip tests possible via the `otel` test-only extra | `otel` extra needed for the bridge half specifically |

## As merged
- The bridge keeps the first span of this process as the root, also when its parent is in another service. Before, such traces were never sent.
- `GET /traces/{id}/otlp` serves the export of a stored trace.
