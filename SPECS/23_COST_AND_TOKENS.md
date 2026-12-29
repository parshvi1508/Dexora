# 23 — Cost + Token Tracking

## Role
Platform engineer closing the "every competitor has cost tracking, we don't" gap. Table stakes.

## Goal
Per-span token + USD cost, per-project rollups, per-model breakdown, free-tier accurate (Groq free = $0 but tokens still counted).

## Target Output
- `migrations/008_cost_tracking.sql`
- `dexora/server/core/pricing.py` (~120 LOC) — pricing table + resolver
- Pricing JSON `dexora/server/core/pricing.json` — model → $/1 M tokens (input, output)
- API: `GET /api/v1/projects/{slug}/cost?from=...&to=...&group_by=model`
- UI tile: per-project cost tile on dashboard
- Nightly job: materialized view refresh

## Schema
```sql
ALTER TABLE spans
    ADD COLUMN tokens_in INT,
    ADD COLUMN tokens_out INT,
    ADD COLUMN cost_usd NUMERIC(12,8) DEFAULT 0;

CREATE MATERIALIZED VIEW mv_cost_daily AS
SELECT project_id, date_trunc('day', started_at) AS day, model,
       SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out,
       SUM(cost_usd) AS cost_usd, COUNT(*) AS spans
FROM spans WHERE model IS NOT NULL
GROUP BY 1, 2, 3;
CREATE INDEX ON mv_cost_daily (project_id, day DESC);
```

## Pricing resolution
`pricing.json` entries:
```json
{
  "llama-3.3-70b-versatile": {"in": 0.0, "out": 0.0, "note": "Groq free"},
  "llama-3.1-8b-instant":    {"in": 0.0, "out": 0.0, "note": "Groq free"},
  "gpt-4o-mini":             {"in": 0.15, "out": 0.60, "source": "openai 2025-12"},
  "gpt-4o":                  {"in": 2.50, "out": 10.00},
  "claude-haiku-5-5":        {"in": 0.80, "out": 4.00},
  "claude-sonnet-5-5":       {"in": 3.00, "out": 15.00},
  "claude-opus-5-5":         {"in": 15.00, "out": 75.00},
  "Qwen/Qwen2.5-7B-Instruct":{"in": 0.0, "out": 0.0, "note": "HF free"}
}
```
Resolver: on ingest, if `model` + `tokens_in/out` present, compute `cost_usd = (in*price_in + out*price_out) / 1_000_000`.
Unknown model: `cost_usd = 0`, log warning counter.

## Attribution cost tracking
Perturbation makes N+1 LLM calls per span. Count them:
- `attribution_tokens_in/out` added to `attributions` table
- Billed to the project that owns the trace
- Separate rollup in UI so users see "attribution overhead = X% of total spend"

## API
```
GET /api/v1/projects/{slug}/cost?from=2026-12-01&to=2026-12-25&group_by=model
→ [{model: "gpt-4o-mini", tokens_in: 1_240_000, tokens_out: 380_000, cost_usd: 0.414, spans: 890}, ...]
```

## UI
Add cost tile to dashboard (vanilla JS reads new endpoint, renders table + spark).

## Tradeoffs
| Gain | Cost |
|---|---|
| Parity with Langfuse / Helicone on cost | Must maintain pricing JSON; model names drift |
| Shows attribution overhead honestly | Users see real Groq-free = $0 and cannot compare to paid — show "Would cost $X on OpenAI" shadow row |
| Materialized view scales queries | 1 nightly refresh job needed |

## ADRs
- **New ADR-059**: Pricing JSON checked into repo, not fetched live. Reason: reproducibility + no runtime network dep
- **New ADR-060**: Materialized view for daily cost rollup. Reason: cheap query on free Neon; refresh nightly
- **New ADR-061**: Attribution cost billed to project of the trace. Reason: user sees total cost of using Dexora

## Metrics
- `cost_usd_total{project,model}` counter
- `tokens_total{project,model,direction}` counter
- `attribution_overhead_ratio` gauge (attribution cost / trace cost)

## Milestone
Dashboard shows "last 7 days: 12 420 tokens, $0.00 (Groq free) — would cost $1.87 on GPT-4o-mini. Attribution added 18 % token overhead."
