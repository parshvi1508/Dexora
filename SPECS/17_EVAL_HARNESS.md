# 17 — Eval Harness for Attribution and Drift

## Role
Evals engineer building the public, reproducible proof that Dexora's attribution and drift signals are real.

## Goal
Ship `make eval` that runs on GitHub Actions nightly against a free hosted Dexora, produces numbers specific enough to defend in an interview.

## Target Output
- `eval/` directory
  - `datasets.py` — downloaders for HaluEval, RAGTruth, TriviaQA-contextual
  - `run_attribution_eval.py` — top-1 localization, Spearman ρ perturbation vs IG, Recall@3
  - `run_drift_eval.py` — synthetic drift injection + KL detection F1
  - `report.py` — writes `eval_report.md` with tables + matplotlib scatter
- `.github/workflows/eval.yml` — nightly on main, uploads report as artifact + updates README badge
- README badge block at top of file: dataset sizes, metric names, numbers, seed

## Datasets (small, free, well-known)
| Dataset | Size used | License | Use |
|---|---|---|---|
| HaluEval QA | 1 000 sampled pairs, seed=42 | MIT | hallucination localization |
| RAGTruth | 500 spans sampled | Apache-2.0 | RAG faithfulness localization |
| TriviaQA-rc | 500 contexts | Apache-2.0 | drift injection base |
| Hand-labeled synthetic (own) | 50 spans | CC-BY | end-to-end sanity |

Store dataset version + sha256 in `eval/datasets_lock.json`. Pin everything.

## Metrics
1. **Top-1 localization accuracy** — did IG's highest-scoring segment match the labeled causal segment?
2. **Recall@3** — is the labeled segment in the top-3 IG segments?
3. **Perturbation-vs-IG Spearman ρ** — rank correlation of segment scores; publish per-dataset
4. **Memory-influence calibration** — AUROC of `memory_influence.score` vs "ignored-retrieved" label on RAGTruth
5. **Drift detection**: inject 20 known prompt deltas, measure precision/recall of KL alerts at threshold 0.1

Report every metric with n, seed, and 95 % bootstrap CI (1 000 resamples).

## Compute
- All runs on GitHub Actions free (2 vCPU, 7 GB RAM, 2 000 min/month)
- Attribution calls hit Dexora Cloud demo instance using a scoped eval API key
- Groq for the underlying LLM calls (free tier: generous but rate-limited; stagger 1 req/s)
- No GPU needed: IG results come from the Kaggle nightly job (spec 16), harness compares cached outputs

## Tradeoffs
| Gain | Cost |
|---|---|
| Public, reproducible numbers = instant-hire signal | Dataset drift as HF hub versions update; pin by sha256 |
| Nightly GHA keeps eval honest (no stale numbers in README) | Uses free CI minutes; cap single run at 25 min |
| Three datasets cover hallucination + RAG + drift | Still not production-faithful; narrative only |

## ADRs to touch
- **ADR-013** (testing strategy) → amend: adds offline eval harness, separate from pytest
- **ADR-029** (QA testing architecture) → amend: evals in `eval/`, unit/integration/load stay in `tests/`
- **New ADR-041**: numbers published must be reproducible with `make eval SEED=42`. Reason: credibility

## Metrics (server side, feeds eval)
- `eval_runs_total{dataset,status}`
- `attribution_top1_accuracy{dataset}` gauge (last known)
- Dashboard tile reads these, UI shows current numbers next to README badge

## Milestone
README top block reads:
> HaluEval top-1 localization **0.72** (n=1000, seed=42). Perturbation↔IG Spearman **0.68**. Drift F1 **0.81**. Reproduce: `make eval`.
