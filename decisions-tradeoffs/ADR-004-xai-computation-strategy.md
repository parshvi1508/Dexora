# ADR-004: XAI Computation Strategy (Dual Path)

**Status**: Replaced by ADR-068 and ADR-073 (30 December 2026).

## Context
Attribution requires either API-based perturbation (universal, slow) or attention extraction (fast, requires open-weight model). Strategy pattern enables runtime selection.

## Decision
ABC AttributionEngine with PerturbationEngine and AttentionEngine. Factory function selects at runtime. Semaphore bounds concurrent computation.

## Layers
- **Strategy**: ABC with compute() method, concrete implementations swap freely
- **Perturbation**: Mask segments, measure output delta, normalize scores
- **Attention**: Falls back to perturbation until Kaggle batch data available
- **Concurrency**: asyncio.Semaphore(5) prevents API rate limit exhaustion

## Edge Cases
- Empty input: returns empty segments/scores, confidence=0.0
- 1000+ segments: max_segments cap, chunking with configurable limit
- API timeout during perturbation: per-segment timeout, partial results valid
- Zero total scores: skip normalization, return raw zeros
- Confidence for uniform distribution: low (max/mean ratio near 1.0)

| Gain | Cost |
|------|------|
| Works with any LLM via API | N+1 API calls per attribution |
| Strategy pattern = extensible | Semaphore limits throughput |
| Deterministic (no model fine-tuning) | Heuristic confidence score |
