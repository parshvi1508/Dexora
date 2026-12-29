# 15 — OTel OTLP Ingest

## Role
Backend engineer adding OpenTelemetry OTLP ingest so any OTel-instrumented LLM app can target Dexora without rewriting its SDK.

## Goal
Accept OTLP/HTTP (protobuf + JSON) traces at `POST /v1/traces` and map GenAI semantic convention attributes onto Dexora's trace + span tables. Keep native `/api/v1/traces/ingest` as fast path.

## Target Output
- `dexora/server/api/otlp.py` (~180 LOC)
- Dependency: `opentelemetry-proto>=1.27.0` (proto only, no SDK, ~2 MB)
- `dexora/server/otlp_mapper.py` mapping module (~150 LOC)
- Example: `demo/otlp_langchain.py` using `openllmetry` or `opentelemetry-instrument`
- Integration tests: `tests/integration/test_otlp_ingest.py`

## Constraints
- No pulling in full `opentelemetry-sdk` on server (adds ~15 MB and import cost)
- Accept both `application/x-protobuf` and `application/json` OTLP
- Reject on size > 1 MiB (reuse existing middleware)
- Max 100 spans per request (OTLP batch cap)
- Latency budget: < 50 ms p99 for a 10-span batch

## Mapping (GenAI semconv → Dexora)
| OTLP field | Dexora column |
|---|---|
| `ResourceSpans.resource.attributes["service.name"]` | `traces.agent_name` |
| `Span.trace_id` | derive deterministic UUIDv5 → `traces.id` |
| `Span.span_id` | UUIDv5 → `spans.id` |
| `Span.parent_span_id` | `spans.parent_span_id` |
| `Span.name` | `spans.name` |
| `Span.start_time_unix_nano` / `end_time_unix_nano` | `spans.started_at` / `ended_at` |
| `attrs["gen_ai.system"]` | `spans.vendor` |
| `attrs["gen_ai.request.model"]` | `spans.model` |
| `attrs["gen_ai.prompt"]` or events `gen_ai.content.prompt` | `spans.input_data` |
| `attrs["gen_ai.completion"]` or events `gen_ai.content.completion` | `spans.output_data` |
| `attrs["gen_ai.usage.input_tokens"]` + `output_tokens` | `spans.tokens_in` / `tokens_out` |
| `Status.code=ERROR` | `spans.status="failed"` |

Unknown attributes land in `spans.metadata` JSONB. span_type inferred: `llm` if `gen_ai.*` present, `tool_call` if `tool.*` present, else `custom`.

## Data flow
1. Parse body (protobuf via `trace_service_pb2.ExportTraceServiceRequest` or JSON)
2. Walk `ResourceSpans → ScopeSpans → Span`
3. Batch-insert traces (dedup on UUIDv5), then spans via existing `executemany`
4. Publish `trace:new` to Redis same as native path
5. Return `{"partialSuccess": {"rejectedSpans": N}}` per OTLP spec

## Tradeoffs
| Gain | Cost |
|---|---|
| Accepts Langfuse, Phoenix, OpenLLMetry, Vercel AI SDK, LlamaIndex callback output | Must track GenAI semconv changes (versioned, use `opentelemetry-semantic-conventions` constants) |
| No Dexora SDK required for adoption | Mapping is lossy for vendor-specific attrs |
| Keeps fast native path for < 1 ms SDK overhead | Second ingest surface to maintain |

## ADRs to touch
- **ADR-005** → amend: Dexora still OTel-compatible by schema, and **accepts OTLP ingest** (no SDK dep; proto only)
- **New ADR-038**: OTLP ingest via proto package, not full SDK. Reason: binary size + startup cost
- **New ADR-039**: Deterministic UUIDv5 from OTLP 16-byte trace_id (namespace = fixed UUID). Reason: idempotent re-ingest

## Metrics
- Add histogram `otlp_ingest_duration_ms{status}` and counter `otlp_spans_ingested_total{vendor}`
- Alert if `rejectedSpans / total > 0.01` over 5 min

## Milestone
End-to-end: `OTEL_EXPORTER_OTLP_ENDPOINT=https://<your-space>.hf.space/v1/traces opentelemetry-instrument python demo/agent.py` → trace visible in UI with correct prompt/completion/model fields.
