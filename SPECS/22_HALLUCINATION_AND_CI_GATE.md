# 22 — Hallucination Detection + CI Gate (The Product)

## Role
AI engineer turning Dexora from "visualizer" into "detector + gate". This spec is the product.

## Goal
Ship two features, both free-tier. Neither is unique: Phoenix has a faithfulness evaluator and Langfuse has a GitHub Action for experiments. What differs is the evidence per claim, checked in code, and a server that needs only Postgres.
1. **Real-time RAG hallucination detector** — fires webhook before user sees bad answer.
2. **Dexora CI Gate GitHub Action** — fails PR when attribution shifts or hallucination AUROC drops on eval set.

## Why This Is The Product
"Look at heatmap" sells nothing. "Catch hallucinations before users see them" sells to RAG teams. "Block prompt-change PRs that regress hallucination" sells to platform teams. Both are measurable.

## Target Output
### Detector
- `dexora/server/engines/hallucination.py` (~200 LOC) — signal fusion
- `dexora/server/api/alerts.py` — webhook config + dispatch
- `migrations/007_hallucination_signals.sql` — stores per-span signal + risk score
- `tests/unit/test_hallucination.py`

### CI gate
- `dexora-ci` npm + PyPI package (thin wrapper)
- `.github/actions/dexora-check/action.yml` — reusable GitHub Action
- Markdown PR comment template
- Example: `examples/ci-gate/README.md`

## Hallucination detector: three signals, fused

### Signal A — attribution-based (local, cheap)
From existing memory-influence score (ADR-022) plus:
- `retrieved_attribution_mass` = sum of attribution on retrieved segments
- `query_attribution_mass` = sum on user query
- `system_attribution_mass` = sum on system prompt
- Rule: `retrieved_mass < 0.15` AND `system_mass > 0.6` AND output is factual → suspect
- Cost: zero extra (reuse perturbation)

### Signal B — NLI entailment (small model, HF free)
1. Decompose output into atomic claims via `llama-3.1-8b-instant` (Groq): "List factual claims as JSON array"
2. For each claim + each retrieved doc, run DeBERTa-v3-large-mnli via HF Inference free tier
3. `claim_support[i] = max_doc entailment prob`
4. `faithfulness = mean(claim_support)` ∈ [0, 1]
5. Cost: 1 Groq call + N·M NLI calls. Cache by `sha1(claim, doc)`

### Signal C — logprob delta (Kaggle batch only)
1. Compute `log P(output | prompt_with_context) − log P(output | prompt_without_context)` on Qwen2.5-1.5B
2. Near-zero or negative → context was ignored
3. Only on sampled or flagged spans (not every span; expensive)

### Fused risk
```
risk = w1 * (1 - retrieved_mass_norm)
     + w2 * (1 - faithfulness)
     + w3 * (context_ignored ? 1 : 0)
```
Defaults: `w1=0.3, w2=0.5, w3=0.2`. Calibrated on RAGTruth; emit when `risk > 0.6`.

## Schema
```sql
CREATE TABLE hallucination_signals (
    span_id UUID PRIMARY KEY REFERENCES spans(id) ON DELETE CASCADE,
    retrieved_mass FLOAT,
    faithfulness FLOAT,
    context_ignored BOOL,
    risk FLOAT NOT NULL,
    claims JSONB,
    unsupported_claims JSONB,
    computed_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_hall_risk ON hallucination_signals (risk DESC) WHERE risk > 0.4;
```

## Alerts
- `POST /api/v1/alerts/webhooks` — register URL + HMAC secret
- Dispatcher: on risk > threshold, POST JSON with span_id, risk, top unsupported claim
- Slack / PagerDuty / GitHub Checks adapters shipped
- Backoff on failure; retry 3x; dead-letter after

## CI gate

### Workflow usage
```yaml
- uses: dexora-ai/ci-gate@v1
  with:
    api-key: ${{ secrets.DEXORA_API_KEY }}
    eval-set: ragtruth-100
    thresholds: |
      hallucination_auroc: -0.02
      attribution_shift_kl: 0.15
      p95_latency_ms: 1500
```
Action runs:
1. Reads the PR's new prompt templates / agent configs from repo
2. Runs 100-sample eval against Dexora hosted eval server
3. Compares to main-branch baseline (stored in Dexora)
4. Posts PR comment table with per-metric delta
5. Fails job on any threshold breach

### Why this ships as a GitHub Action
PR gate fits the AI engineer workflow already. No new UI. No new habit.

## Datasets used
- RAGTruth (span-level hallucination; primary eval)
- HaluEval QA (secondary)
- 50 synthetic adversarial prompts (own seed, injection-adjacent)

## Target numbers (published after calibration)
- RAGTruth response-level AUROC ≥ 0.75
- Response-level F1 ≥ 0.60
- False-positive rate at 95 % TPR ≤ 0.20
- Detection latency < 2 s p95 for a 2 K-token span (Signals A + B only)

## Tradeoffs
| Gain | Cost |
|---|---|
| Real product, not a visualization | Three signals to maintain + calibrate |
| Free-tier (Groq + HF Inference + attribution reuse) | NLI calls hit HF rate limit; batch + cache |
| CI gate hooks into existing PR workflow | Adds Dexora as critical dependency |
| Numbers are publishable and reproducible | Calibration drifts; re-run nightly |

## ADRs
- **New ADR-056**: Hallucination risk = weighted sum of three signals, not single LLM-judge. Reason: cheaper, explainable, calibratable
- **New ADR-057**: CI gate as GitHub Action, not server-side. Reason: reusable, no Dexora UI needed
- **New ADR-058**: NLI model = DeBERTa-v3-large-mnli via HF Inference. Reason: free, 435 M params, well-benchmarked
- **Amend ADR-022** (memory influence): now feeds hallucination risk; score used, not endpoint

## Metrics
- `hallucination_risk_p50/95/99` gauge
- `webhook_dispatch_duration_ms` histogram
- `ci_gate_runs_total{status}` counter
- `claim_decomposition_cache_hit_ratio` gauge

## Milestone
1. Demo: inject a known hallucinating RAG prompt. Dexora fires Slack alert in < 2 s with span link + unsupported claim.
2. Demo: open a PR changing system prompt. CI gate runs, posts PR comment with AUROC delta. Threshold-fail blocks merge.
