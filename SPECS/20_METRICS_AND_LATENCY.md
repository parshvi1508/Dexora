# 20 — Metrics, Latency Budget, Compute Reduction

## Role
Performance engineer making Dexora cheap enough to run on a sleeping free box and still look fast in a demo.

## Goal
Publish real latency numbers. Cut Groq token spend 3×. Drop p95 online attribution under 1.5 s for a 1 K-token span.

## Target Output
- `dexora/server/core/metrics.py` — Prometheus client + histograms (replaces in-memory dict in `main.py`)
- `/api/v1/metrics` returns Prometheus text format (Grafana-free via `pushgateway` optional)
- `dexora/server/engines/xai.py` — segment cache, parallel bump, entropy-based skip
- `bench/` directory: `locust` script + `make bench` → writes `bench_report.md`
- README table with p50 / p95 / p99 for key endpoints

## Latency targets (free-tier Neon + Upstash + HF)
| Endpoint | p50 | p95 | p99 |
|---|---|---|---|
| `POST /api/v1/traces/ingest` (10 spans) | 40 ms | 120 ms | 200 ms |
| `POST /v1/traces` (OTLP, 10 spans) | 50 ms | 150 ms | 250 ms |
| `GET /api/v1/traces?limit=50` | 60 ms | 180 ms | 300 ms |
| `GET /api/v1/traces/{id}` with inline payloads | 25 ms | 90 ms | 150 ms |
| `GET /api/v1/traces/{id}` with offloaded payload (cold R2) | 120 ms | 300 ms | 500 ms |
| `POST /api/v1/attributions/compute` (1 K tokens, Groq) | 800 ms | 1 500 ms | 2 500 ms |
| WS live frame delivery | 30 ms | 80 ms | 150 ms |

## Compute reductions (online attribution)
1. **Segment cache** — SHA-1 of `(model, input_segment, output)` → cached score in Redis 24 h. Hit ratio target > 40 % for demo repeat traffic.
2. **Entropy-based skip** — skip segments whose token entropy < 2.0 bits (boilerplate, stopwords heavy). Saves ~20 % API calls.
3. **Adaptive concurrency** — raise `xai_max_concurrent` from 5 to 12 when Groq rate-headroom > 50 %. Monitor `x-ratelimit-remaining-tokens`.
4. **Early exit stays, lower threshold** — 0.85 instead of 0.9. Empirically catches 95 % of info at 30 % cost (justify in spec 17 eval).
5. **Shared baseline output** — compute once per span, reuse across perturbations (already done; document).
6. **Batch perturbation via Groq batch API** — when ≥ 8 segments active, send as single chat with structured output. 1 round-trip, not 8.
7. **Prompt truncation** — cap perturbation prompts at 1 024 tokens; truncate middle (keep first 256 + last 768). Saves tokens on long RAG prompts.

## Model picks (2026, current, cheap, fast)
Online LLM (Groq free):
- Default: **`llama-3.3-70b-versatile`** (Dec 2024 release, Groq ~275 tok/s)
- Judge / classifier: **`llama-3.1-8b-instant`** (~750 tok/s on Groq)
- Fallback via HF Inference: **`Qwen/Qwen2.5-7B-Instruct`** (free, slower)

Avoid: `llama-3-8b`, `mixtral-8x7b-32768` (Groq is phasing out Mixtral), `gemma-7b` (deprecated), any `gpt-3.5`.

Pin models in `config.py`:
```python
LLM_DEFAULT = "llama-3.3-70b-versatile"
LLM_JUDGE = "llama-3.1-8b-instant"
LLM_FALLBACK_HF = "Qwen/Qwen2.5-7B-Instruct"
```

## Metrics (Prometheus) to add
- `dexora_http_requests_total{path,method,status}` counter
- `dexora_http_duration_seconds{path,method}` histogram (buckets 0.01, 0.05, 0.1, 0.3, 1, 3)
- `dexora_llm_tokens_total{model,direction}` counter (direction=in|out)
- `dexora_llm_cost_usd_total{model}` counter (0 on Groq free; wired for paid upgrade)
- `dexora_attribution_duration_seconds{method}` histogram
- `dexora_attribution_cache_hit_ratio` gauge
- `dexora_dlq_depth` gauge
- `dexora_blob_cache_hit_ratio` gauge
- `dexora_redis_commands_per_min` gauge (watch Upstash 10 k/day limit)
- `dexora_neon_size_mb` gauge (polled hourly)

Dashboard: either Grafana Cloud free (10 k active series) or render minimal health tiles in the Dexora UI itself.

## Benchmarks (ship with the project)
- `make bench` runs 3 scenarios via `locust` against hosted demo:
  - `ingest_steady`: 50 req/s mixed sizes, 5 min
  - `attribution_burst`: 10 concurrent `/attributions/compute`, 2 min
  - `trace_browse`: 20 req/s GET traces + spans, 5 min
- Writes `bench_report.md` with p50/p95/p99 tables + flamegraph link (optional: py-spy on local)
- Nightly GH Action runs on main, comments PRs if p95 regresses > 20 %

## Tradeoffs
| Gain | Cost |
|---|---|
| Prometheus format = future Grafana/Datadog portability | `prometheus_client` adds ~1 MB; worth it |
| Segment cache + batch Groq cuts 3× tokens | Cache poisoning risk if model version changes → key includes model |
| Published numbers kill "no real bench" critique | GH Actions bench time budget: 15 min cap |
| Llama-3.3-70b-versatile faster + cheaper than 70b-8192 on Groq | Model name drift; pin by config and watch Groq deprecation feed |

## ADRs to touch
- **ADR-017** (gzip + timing middleware) → amend: real Prometheus histograms replace in-memory dict
- **ADR-018** (connection pool tuning) → amend: raise min pool to 2, add `statement_cache_size` tuning for asyncpg
- **New ADR-046**: Prometheus text format over OpenMetrics-only. Reason: Grafana Cloud free tier compatibility
- **New ADR-047**: Model pins `llama-3.3-70b-versatile` + `llama-3.1-8b-instant`. Reason: current, Groq-fast, not deprecated
- **New ADR-048**: Segment-cache in Redis with 24 h TTL. Reason: Upstash command budget tight; 40 %+ hit saves tokens and commands both

## Milestone
README latency section with actual p50/p95/p99 from last nightly bench + Grafana (or inline UI) tile showing live `cache_hit_ratio` and `dlq_depth`.
