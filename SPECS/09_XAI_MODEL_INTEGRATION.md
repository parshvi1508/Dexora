# 09 — XAI Model Integration Engineer

## Role
Senior ML engineer wiring Dexora's XAI attribution engine to real model inference. Currently the perturbation engine calls an external LLM endpoint that doesn't exist. This spec makes it real.

## Goal
Make `dexora/server/engines/xai.py` perform actual LLM inference for perturbation-based attribution. Two paths: Kaggle GPU (batch, attention extraction) and free API (live, perturbation). No paid APIs. No local GPU.

## Target Output
- Working perturbation attribution against a real LLM endpoint
- Kaggle notebook for batch attention extraction (GPU)
- Sentence similarity via `all-MiniLM-L6-v2` or SequenceMatcher fallback
- Import/export pipeline tested end-to-end
- XAI results visible via existing `/api/v1/spans/{span_id}/attribution` endpoint

## Constraints
- **No paid APIs**. Free-tier only (Groq free, Together.ai free, HuggingFace Inference API free, or Kaggle)
- **No PyTorch in main server**. Server runs on 512MB RAM. Embedding model must be <50MB or use API
- **Kaggle GPU**: 30 hrs/week free. Use for attention extraction batch jobs only
- **Perturbation path must work without GPU**: API calls to free LLM endpoint
- **SequenceMatcher fallback**: If no embedding model available, `difflib.SequenceMatcher` for output comparison (already partially in xai.py)

## Free LLM Options for Perturbation

| Provider | Model | Free Tier | Rate Limit |
|----------|-------|-----------|------------|
| Groq | Llama 3.1 8B | Free, 30 req/min | Best for live perturbation |
| Together.ai | Llama 3.1 8B | $1 free credit | Good fallback |
| HuggingFace Inference | Mistral 7B | Free (rate limited) | Slow, queue-based |
| Kaggle Notebook | Llama 3.1 8B (local) | 30 hrs/week GPU | Batch only |

**Recommendation**: Groq as primary (fast, free, 30 req/min). SequenceMatcher as zero-dependency fallback. Kaggle for batch attention extraction.

## Implementation Map

### Layer 1: LLM Client Abstraction
```
server/engines/llm_client.py  — async client with provider switching
```
- `LLMClient` base class with `generate(prompt: str) -> str`
- `GroqClient` — calls Groq free API (Llama 3.1 8B)
- `FallbackClient` — returns empty string (triggers SequenceMatcher path)
- Provider selected via `LLM_PROVIDER` env var (groq | fallback)
- API key via `LLM_API_KEY` env var
- Retry with exponential backoff (3 attempts)
- Semaphore-bounded concurrency (already exists in xai.py)

### Layer 2: Wire XAI Engine to Real LLM
```
server/engines/xai.py  — modify PerturbationStrategy to use LLMClient
```
- Currently constructs httpx calls to `settings.llm_endpoint`
- Replace with `LLMClient.generate()` calls
- Keep SequenceMatcher as similarity metric (zero dependency)
- Add optional embedding similarity if `sentence-transformers` installed
- Output comparison: `1.0 - SequenceMatcher(original, perturbed).ratio()`

### Layer 3: Kaggle Notebook
```
notebooks/kaggle_attention.ipynb  — attention extraction notebook
```
- Accepts exported JSON from `GET /api/v1/traces/export?needs_attribution=true`
- Loads Llama 3.1 8B via transformers (Kaggle GPU)
- Extracts attention weights from final layer
- Aggregates per input segment
- Outputs JSON matching `POST /api/v1/attributions/import` schema
- Includes cell for uploading results back via API

### Layer 4: Embedding Similarity (Optional Enhancement)
```
server/engines/embedder.py  — lightweight embedding for better similarity
```
- Try `sentence-transformers` all-MiniLM-L6-v2 (22MB)
- If not installed, fall back to SequenceMatcher
- Lazy load: model loaded on first attribution request, cached in memory
- Skip entirely on Render (512MB RAM). Use on local/Kaggle only
- Config: `USE_EMBEDDINGS=true|false` (default false)

## Validation Criteria
- [ ] `POST /api/v1/spans/{span_id}/attribution` returns real scores from real LLM
- [ ] Scores are normalized (sum ≈ 1.0)
- [ ] Confidence reflects number of perturbation runs vs segment count
- [ ] Kaggle notebook runs end-to-end on free GPU
- [ ] Import endpoint accepts Kaggle output, scores visible via API
- [ ] SequenceMatcher fallback works with no API key set
- [ ] Groq rate limit handled gracefully (429 → retry with backoff)

## Configuration
```env
# .env additions
LLM_PROVIDER=groq           # groq | fallback
LLM_API_KEY=gsk_...         # Groq API key (free)
LLM_MODEL=llama-3.1-8b-instant
USE_EMBEDDINGS=false         # true only with enough RAM
XAI_MAX_CONCURRENT=5         # already exists
```
