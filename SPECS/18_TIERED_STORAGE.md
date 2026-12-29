# 18 — Tiered Storage: Neon Hot + R2 Cold

## Role
Storage engineer keeping Neon under 0.5 GB forever while retaining every trace payload for analysis.

## Goal
Inline small payloads in Neon JSONB; offload large or aged payloads to Cloudflare R2; serve reads transparently.

## Target Output
- `migrations/004_payload_offload.sql` — adds `payload_url`, `payload_inline`, index
- `dexora/server/core/blob.py` (~120 LOC) — R2 client using `boto3` S3 API or `httpx` presigned PUT
- `dexora/server/pipeline.py` — offload step in trace processor
- `dexora/server/api/traces.py` — transparent fetch on read (cached in Redis 1 h)
- Scheduled task: nightly offload for spans older than 7 days

## Schema change
```sql
ALTER TABLE spans
  ADD COLUMN payload_url TEXT,
  ADD COLUMN payload_inline BOOLEAN NOT NULL DEFAULT TRUE,
  ADD COLUMN payload_bytes INT;
CREATE INDEX spans_payload_inline_idx ON spans (payload_inline) WHERE payload_inline = FALSE;
```

## Rules
- If `len(input_data_json) + len(output_data_json) ≤ 8192 bytes` → keep inline (`payload_inline=true`)
- Else → upload to R2 at `spans/{yyyy}/{mm}/{span_id}.json.zst` (zstd level 3; ~4× ratio for LLM text), set `payload_url`, null out `input_data`/`output_data`
- Attribution JSONB (scores) stays inline — small and read-often
- Attention tensors (spec 16) always R2, never inline

## Retention
- Postgres rows: forever (metadata + inline small payloads)
- R2 objects: 90 days lifecycle rule, then delete
- Nightly task re-runs offload on anything >7 days old still inline

## Read path
1. Fetch span row from PG
2. If `payload_inline=true` → return
3. Else: Redis GET `blob:{span_id}` (1 h TTL)
4. Miss → signed GET from R2, zstd-decompress, populate response + Redis
5. Metric: `blob_cache_hit_ratio` should be > 0.7 for UI browsing

## Capacity math
- Neon free = 500 MB
- Span row metadata ≈ 400 B, inline payload ≤ 8 KB → ~60 K spans at full inline, ~500 K spans with 90 % offloaded
- R2 free = 10 GB storage + 1 M Class A ops + 10 M Class B ops/month, zero egress
- At 90 % offload with zstd 4×: fits ~5 M typical spans

## Tradeoffs
| Gain | Cost |
|---|---|
| Neon stays under free tier indefinitely | Extra hop on cold payload read (~80 ms R2 fetch) |
| R2 zero egress → UI browsing cheap | Must manage R2 credentials on server |
| zstd compression ≈ 4× for LLM text | Compression CPU cost ≈ 1 ms per 8 KB |
| Attribution JSONB stays inline → fast UI | Big-attribution spans will push rows |

## ADRs to touch
- **ADR-007** (JSONB for trace payloads) → amend: JSONB **for small payloads only**; large payloads to R2
- **ADR-010** (caching strategy) → amend: adds blob cache layer
- **New ADR-042**: R2 chosen over B2/S3 for zero-egress. Reason: free tier UI browsing
- **New ADR-043**: zstd level 3 for payloads. Reason: 4× compression at 1 ms cost

## Metrics
- Counter `blob_uploads_total{status}`
- Histogram `blob_fetch_duration_ms`
- Gauge `inline_payload_bytes_p99`, `offloaded_payload_count`
- Alert if Neon size > 400 MB (tripwire for free tier)

## Milestone
`SELECT pg_database_size('neondb') / 1024 / 1024` holds under 50 MB after ingesting 10 K real traces, with all payloads readable via UI.
