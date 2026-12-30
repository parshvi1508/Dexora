# ADR-020: Perturbation as Default Attribution Method

**Status**: Replaced by ADR-068 and ADR-073 (30 December 2026).

## Context
XAI attribution needs to explain why an LLM produced its output. Two paths: input perturbation (mask segments, measure output delta via API) or attention extraction (requires open-weight model on GPU).

## Decision
Perturbation as default path. Attention extraction via Kaggle batch workflow only.

## Rationale
- **No local GPU**: i7-8665U 16GB, no CUDA. Perturbation uses existing LLM API calls
- **Universal**: Works with any model (GPT-4, Claude, Llama via API). Attention only works with open-weight models
- **Deterministic**: No model weights needed. Character-overlap similarity as zero-dependency fallback (no sentence-transformers in main server = no PyTorch = stays under 512MB Render)
- **Kaggle for depth**: Free GPU for attention extraction when deeper analysis needed. Batch workflow via export/import endpoints

## Layers
- **Strategy pattern**: ABC AttributionEngine, PerturbationEngine + AttentionEngine swap at runtime
- **Concurrency**: asyncio.gather for parallel segment perturbation, semaphore(5) bounds API rate
- **Optimizations**: Skip segments <10 tokens, early exit at >0.9 attribution, deduplication

| Gain | Cost |
|------|------|
| Works everywhere, no GPU | N+1 API calls per attribution |
| Character-overlap = zero deps | Less accurate than embedding similarity |
| Concurrent perturbation | Semaphore limits throughput to 5 |
| Early exit optimization | May miss secondary attributions |
