# 06 — ML / Inference Engineer

## Role
Senior ML engineer building Dexora's core differentiator: XAI attribution engine + inference router. This is what separates Dexora from Langfuse/LangSmith.

## Goal
Build two engines:
1. **XAI Attribution**: Given a span (LLM call), explain WHY the model produced that output by scoring which input segments drove the decision
2. **Inference Router**: Classify query complexity, route to cheapest capable model

Both must work without local GPU. CPU-friendly for live demo, Kaggle GPU for batch analysis.

## Target Output
- Attribution engine (two paths: perturbation + attention extraction)
- Complexity classifier for inference routing
- Synthetic agent evaluation suite (5 agents, ground truth validation)
- <800 LOC total for both engines

## Constraints
- **No local GPU**. Perturbation path = API calls to target LLM (works anywhere)
- **Kaggle GPU** for attention extraction from open-weight models
- **No PyTorch/TensorFlow in main server** (too heavy for 512MB Render). XAI lives in separate module, Kaggle notebook, or lightweight CPU path
- **Attribution accuracy >70%** on synthetic suite (agents 1-4)
- **Router accuracy >80%** on labeled test set

## XAI Attribution Engine

### Path 1: Input Perturbation (Primary — works everywhere)

**How it works:**
1. Take span's input (prompt segments: system prompt, user query, retrieved docs, memory, tool results)
2. For each segment, create a perturbed input with that segment removed/masked
3. Run each perturbed input through same LLM API
4. Compare perturbed output to original output (semantic similarity)
5. Attribution score = how much output changed when segment was removed

**Algorithm:**
```
Input: original_prompt (segmented), original_output, model_api
Output: attribution_scores[]

for each segment in original_prompt:
    perturbed = original_prompt with segment replaced by "[MASKED]"
    perturbed_output = model_api(perturbed)
    similarity = cosine_similarity(embed(original_output), embed(perturbed_output))
    attribution_scores[segment] = 1.0 - similarity  # higher = more influential

normalize(attribution_scores)  # sum to 1.0
```

**Embedding for similarity**: Use sentence-transformers `all-MiniLM-L6-v2` (22MB, runs on CPU in <100ms per comparison). Or: Levenshtein distance as zero-dependency fallback.

**Cost**: N+1 API calls per attribution (N segments). Typical trace: 3-5 segments = 4-6 API calls. At GPT-4o-mini pricing (~$0.15/1M tokens): ~$0.001 per attribution.

**Optimization**: 
- Run perturbations concurrently (asyncio.gather, semaphore max 5)
- Cache embedding model in memory (load once)
- Skip segments shorter than 10 tokens (too small to influence)
- Early exit: if first segment has >0.9 attribution, skip remaining

### Path 2: Attention Extraction (Kaggle GPU — deeper analysis)

**How it works:**
1. Load open-weight model (Llama 3.1 8B via transformers library)
2. Run forward pass on span's input
3. Extract attention weights from final layer
4. Aggregate attention per input segment (mean attention over segment's tokens)
5. Normalize to attribution scores

**Kaggle notebook workflow:**
1. Export traces needing deep analysis to JSON (API endpoint: `GET /api/v1/traces/export?needs_attribution=true`)
2. Upload to Kaggle notebook
3. Notebook runs attention extraction, produces attribution JSON
4. Import results back (API endpoint: `POST /api/v1/attributions/import`)

**Trade-off**: Not real-time. Batch process. Results appear minutes/hours after trace captured. But more accurate and shows deeper ML understanding in portfolio.

### Memory Influence Score (RAG-Specific)

For retrieval-augmented agents, special metric:
```
memory_influence = attribution_score(retrieved_chunks) / attribution_score(user_query)
```
- If >1.0: retrieved memory dominates the response (potential issue)
- If <0.3: memory barely influences output (retrieval may be irrelevant)
- Displayed as "Memory Override Risk" in dashboard

## Inference Router

### Complexity Classifier

**Approach**: Rule-based + lightweight ML (no GPU needed).

**Rule-based features (extracted from prompt):**
1. Token count (short = simple)
2. Number of entities (NER via spaCy small model, 15MB)
3. Reasoning depth keywords ("compare", "analyze", "step by step" = complex)
4. Code presence (backticks, function signatures = complex)
5. Multi-hop indicators ("first...then...finally" = complex)
6. Domain specificity (jargon density via TF-IDF against general corpus)

**Scoring**: Weighted sum of features → complexity score 1-5.

**Routing logic:**
```
Score 1-2: Route to cheapest model (GPT-4o-mini, Llama 3.1 8B)
Score 3:   Route to mid-tier (GPT-4o, Qwen 2.5 7B)
Score 4-5: Route to strongest available model (GPT-4, Claude)
```

**Why not an ML classifier?** A trained classifier needs labeled data and a model to serve. Rule-based is transparent (you can explain every routing decision), needs no training data, and runs in <1ms. For portfolio: shows pragmatic engineering judgment over ML-for-everything tendency.

**Future upgrade path**: Log all (prompt, complexity_score, routing_decision, outcome) tuples. After 1000+ labeled examples, train a small classifier (logistic regression or decision tree). A/B test against rule-based. Document the upgrade path in README even if not implemented.

## Synthetic Agent Evaluation Suite

5 agents with known decision logic. Ground truth for attribution accuracy.

### Agent 1: Keyword Selector
- **Logic**: Always picks document containing keyword "PRIORITY"
- **Expected attribution**: >0.7 on chunk containing "PRIORITY"
- **Test**: 100 runs, vary document order and content

### Agent 2: Majority Voter
- **Logic**: Picks answer appearing in 2+ of 3 retrieved chunks
- **Expected attribution**: Spread across agreeing chunks (each >0.2)
- **Test**: 100 runs, vary which chunks agree

### Agent 3: Recency Bias
- **Logic**: Always prefers document with most recent date
- **Expected attribution**: >0.5 on date field of chosen document
- **Test**: 100 runs, vary dates and content

### Agent 4: Contrarian
- **Logic**: Picks minority answer (contradicts 2 of 3 chunks)
- **Expected attribution**: >0.5 on minority chunk
- **Test**: 100 runs, verify attribution identifies the dissenting source

### Agent 5: Random
- **Logic**: Random selection, no pattern
- **Expected attribution**: Diffuse, no single segment >0.3
- **Test**: 100 runs, verify max attribution <0.3 (confirms system detects lack of signal)

### Evaluation Metrics
```
Accuracy = runs where top-attributed segment matches known causal segment / total runs

Targets:
- Agents 1-4: >70% accuracy
- Agent 5: max attribution <0.3 in >80% of runs
```

## Drift Detection

**KL Divergence on Attribution Distributions:**

1. Establish baseline: Run 100 traces, compute mean attribution distribution per segment type
2. For each new trace, compute attribution distribution
3. KL divergence between new trace and baseline
4. If KL divergence > threshold (default 0.5): trigger drift alert

```python
import numpy as np


def kl_divergence(p, q, epsilon=1e-10):
    p = np.array(p) + epsilon
    q = np.array(q) + epsilon
    p = p / p.sum()
    q = q / q.sum()
    return np.sum(p * np.log(p / q))
```

**Alert conditions:**
- Single trace KL > 2.0: immediate alert (anomaly)
- Rolling 50-trace average KL > 0.5: drift alert (gradual shift)
- Baseline auto-refreshes every 500 traces (configurable)

## Steps
1. Implement perturbation engine (`engines/xai.py`)
2. Implement embedding similarity (all-MiniLM-L6-v2 via sentence-transformers, or Levenshtein fallback)
3. Implement memory influence score calculator
4. Build synthetic agent suite (5 agents in `tests/synthetic/`)
5. Run perturbation engine against synthetic suite, measure accuracy
6. Implement drift detection (`engines/drift.py`)
7. Build Kaggle notebook for attention extraction (Path 2)
8. Implement import/export endpoints for Kaggle workflow
9. Build complexity classifier (`engines/router.py`)
10. Build labeled test set (200 prompts with complexity scores)
11. Evaluate router accuracy

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| Perturbation over attention (default) | Works with any model, no GPU | N+1 API calls, slower |
| Rule-based router over trained classifier | Transparent, no training data | Less accurate, manual feature engineering |
| all-MiniLM-L6-v2 for similarity | Fast CPU inference, small model | Less accurate than larger models |
| Levenshtein fallback | Zero dependencies | Much less accurate for semantic similarity |
| Batch Kaggle workflow over live attention | Free GPU, deeper analysis | Not real-time |
| KL divergence over JS divergence | Sensitive to distribution changes | Asymmetric (order matters), unbounded |

## Stress Tests
- Attribution on span with 20 segments → concurrent perturbation <30s total
- Attribution on span with 0 segments → return empty scores, no error
- Drift detection on 10K traces → KL computation <1s total
- Router on 1000 prompts → <1s total (rule-based)
- Synthetic suite full run → <10 minutes (perturbation path, API-bound)

## Edge Cases
- LLM API rate limit during perturbation → retry with backoff, partial results marked incomplete
- Identical input segments → deduplicate perturbation calls
- Empty LLM output → attribution scores all 0.0, flagged as "no signal"
- Very long prompt (10K+ tokens) → segment into chunks of ~500 tokens, attribute per chunk
- Model returns different output for same input (non-deterministic) → run perturbation 3x, average scores
- Drift baseline with <10 traces → refuse to compute, return "insufficient data"
- All attribution scores nearly equal → flag as "diffuse attribution" (similar to Agent 5 pattern)
- Negative KL divergence (numerical error) → clamp to 0.0
