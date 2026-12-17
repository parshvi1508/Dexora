# ADR-034: Export Only LLM Spans for Attention Attribution

## Context
The Kaggle export endpoint (`GET /traces/export`) originally returned all span types: `llm_call`, `chain`, `tool`, `retriever`. Chain spans contain minimal input data (just `{context, question}`) that parses into 1-2 short segments, producing meaningless 100% single-segment attribution scores.

## Decision
Filter export to `span_type = 'llm_call'` only. Chain, tool, and retriever spans are excluded from attention extraction.

## Rationale
- **LLM spans have full prompts**: System instructions + retrieved context + user query = 3 segments, 300+ tokens each
- **Chain spans have sparse input**: Just the question and short context reference, often <50 tokens total
- **Attribution quality**: 3-segment LLM spans produce differentiated scores (e.g., context 75%, instructions 15%, query 10%). Single-segment chain spans always produce trivial 100% scores.
- **GPU efficiency**: Processing only LLM spans reduces Kaggle runtime by ~60% (17 spans vs 34+)

## Impact
- Export count drops from ~34 to ~17 spans per demo run
- All exported spans now have rich enough input for meaningful attribution
- Chain/tool spans still receive perturbation-based attribution server-side (ADR-020)

| Gain | Cost |
|------|------|
| Every exported span produces meaningful attribution | No attention data for chain/tool spans |
| Faster Kaggle processing | Must rely on perturbation for non-LLM spans |
| Cleaner results, no trivial 100% scores | Filter is span_type-based, not content-based |
