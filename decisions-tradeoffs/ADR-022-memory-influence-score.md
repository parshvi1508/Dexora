# ADR-022: Memory Influence Score for RAG Attribution

## Context
RAG agents mix user query with retrieved documents. Need to quantify how much retrieved memory influences the output vs the user's own query.

## Decision
Memory influence = attribution(retrieved_chunks) / attribution(user_query). Computed from segmented attribution output.

## Rationale
- **RAG-specific signal**: Not available in Langfuse/LangSmith. Unique Dexora differentiator
- **Built on existing attribution**: Reuses perturbation scores, no extra API calls
- **Actionable thresholds**: >1.0 = memory override risk, <0.3 = retrieval may be irrelevant
- **Label-based**: Uses segment labels (system_prompt, user_query, retrieved, etc.) to partition scores

## Risk Levels
- `high` (>1.0): Retrieved memory dominates response — potential hallucination from stale docs
- `normal` (0.3–1.0): Balanced influence — healthy RAG behavior
- `low` (<0.3): Memory barely influences — retrieval may be irrelevant or broken
- `memory_override`: No query signal detected — all attribution on retrieved chunks
- `no_data`: Empty attribution — cannot compute

| Gain | Cost |
|------|------|
| Unique RAG observability signal | Requires labeled segments |
| No extra API calls | Accuracy depends on perturbation quality |
| Clear actionable thresholds | Thresholds are heuristic, may need tuning |
