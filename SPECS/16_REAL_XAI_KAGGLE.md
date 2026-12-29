# 16 — Real XAI on Kaggle (Integrated Gradients + Attention Rollout)

## Role
ML engineer replacing the "SequenceMatcher-on-strings dressed as XAI" critique with a real, batch gradient-based attribution path, running free on Kaggle T4.

## Goal
Implement two batch methods on Kaggle and import results back to Dexora. Keep live perturbation as the cheap online path. Publish a Spearman correlation between the two on a held-out set.

## Target Output
- `notebooks/kaggle_ig_attribution.ipynb` (replaces or sits beside current attention notebook)
- Kaggle notebook outputs JSON upload to Cloudflare R2, POSTs summary + URL to `/attributions/import`
- `dexora/server/engines/xai_gradient.py` (~120 LOC) — import + persist path; gradient compute stays in notebook
- `dexora/server/api/attributions.py` — add `POST /attributions/import_batch` endpoint accepting list

## Model choice (2026 current, free, fits T4 16 GB fp16)
Primary: **Qwen2.5-1.5B-Instruct** (1.5 B params, ~3 GB fp16, 128 K ctx, Dec 2024 release, actively maintained).
Fallback: **Llama-3.2-1B-Instruct** (1.2 B params, 128 K ctx).
Avoid: Llama-2, GPT-2, OPT, BLOOM (deprecated / weaker).

Why small: Kaggle T4 has 16 GB. `captum.LayerIntegratedGradients` with 50 steps + attention rollout for a 2 K-token prompt fits only for ≤ 3 B fp16. A 7 B model OOMs at 50 steps.

## Methods
### Integrated Gradients (primary gold signal)
- Target: output token log-prob
- Baseline: pad-token embedding
- Steps: 50 (ADR tradeoff: 20 is 2× faster, 50 gives stable scores per Sundararajan 2017)
- Layer: input embeddings (`model.get_input_embeddings()`)
- Aggregation: L2 norm across hidden dim, sum over output tokens, group into Dexora segments by span's existing segment offsets (reused from `PerturbationEngine._segment`)

### Attention Rollout (cheap second signal)
- Abnar & Zuidema 2020: recursive attention-weight multiplication across layers with residual connection
- Head-aggregation: mean (not max — more stable per Chefer 2021)
- Output: per-input-token score, aggregated to segments
- Cost: one forward pass per span. 100× cheaper than IG

## Pipeline
1. Dexora server: `POST /kaggle/export?since=<ts>&limit=200` returns span batch as JSON
2. Kaggle notebook:
   - `kaggle datasets download` or direct fetch from Dexora signed URL
   - For each span: load model once, tokenize, run IG + rollout
   - Upload per-span JSON to R2 `attributions/{span_id}.json`
   - Compact batch result: `{span_id, ig_scores[], rollout_scores[], model, method_version, r2_url}` → POST to `/attributions/import_batch`
3. Server: persists two rows per span (method=`integrated_gradients`, method=`attention_rollout`), scores JSONB, confidence from max attribution concentration
4. UI: attribution view toggles between perturbation / IG / rollout heatmaps

## Compute + latency budget
- Kaggle session: 9 h max, 30 GPU-h/week
- Per-span cost: IG ≈ 3 s (1.5 B, 50 steps, 2 K tokens); rollout ≈ 0.08 s
- 200 spans / batch = ~10 min GPU time. Fits easily
- Server import: < 100 ms (JSONB insert + Redis publish)

## Tradeoffs
| Gain | Cost |
|---|---|
| Real gradient attribution kills "shallow XAI" verdict | Batch only; latency ≫ online perturbation |
| Two methods allow cross-check for calibration | Two new JSONB rows per span → storage pressure (handled by spec 18) |
| Qwen2.5-1.5B current, actively maintained | Only works on Qwen/Llama vocab; closed-model spans still get perturbation only |
| `captum` is a mature lib (not reinventing) | Adds `torch` + `transformers` to the Kaggle image, not the server image |

## ADRs to touch
- **ADR-004** (XAI strategy) → amend: path 2 now IG + rollout via `captum`, not raw attention-only extraction
- **ADR-020** (perturbation default) → amend: still default for online; IG is gold reference, not default
- **ADR-033** (attention confidence scoring) → amend: confidence now derived from top-k mass concentration (Gini of scores)
- **New ADR-040**: Qwen2.5-1.5B as reference model, pinned by revision hash. Reason: reproducibility

## Metrics
- Counter `kaggle_batch_runs_total{status}`
- Gauge `attribution_methods_per_span` (should trend to 3 for sampled spans)
- Histogram `attribution_import_duration_ms`

## Milestone
One span in UI showing three heatmaps side by side: perturbation (live), IG (Kaggle), rollout (Kaggle). Legend shows Spearman ρ between perturbation and IG for that span.
