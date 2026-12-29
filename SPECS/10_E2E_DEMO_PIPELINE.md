# 10 — End-to-End Demo Pipeline

> **Superseded on 2026-12-29.** The `demo/` folder was removed: it showed attribution and drift, which are not part of v1. The README quickstart is the demo.

## Role
Integration engineer proving Dexora works as a complete system. No simulations. Real agent → real traces → real attribution → real drift detection.

## Goal
Build a runnable demo that an interviewer can execute in one command (or see at a deployed URL). Real LangChain agent traced through Dexora SDK, attribution computed, drift baseline established.

## Target Output
- Demo agent script (`demo/run_agent.py`) — real LangChain RAG agent
- Seed script (`demo/seed_data.py`) — populates DB with demo traces for deployed instance
- One-command local demo (`make demo` or `python demo/run_agent.py`)
- API returns real traces at deployed URL
- README section with screenshots/GIFs

## Constraints
- **No paid LLMs for demo agent**. Use Groq free tier (Llama 3.1 8B) for agent LLM calls
- **Demo must complete in <2 minutes** on local machine
- **Demo agent must be realistic**: RAG Q&A agent with document retrieval, not a toy echo bot
- **Seed data must look real**: realistic agent names, trace durations, model names, span types
- **No mock data in production DB**. Seed script tagged so it can be cleared

## Demo Agent Design

### What It Does
Simple RAG agent using LangChain:
1. Loads 3-5 small documents (included in `demo/documents/`)
2. User asks a question
3. Agent retrieves relevant docs (simple TF-IDF or FAISS with small embeddings)
4. Agent generates answer via Groq free API
5. All steps traced via Dexora SDK

### Why This Agent
- Shows trace ingestion working (multiple spans: retrieval, LLM call, chain)
- Shows attribution working (which document chunk drove the answer)
- Shows memory influence score (retrieved doc vs user query attribution)
- Shows drift detection (run agent 10 times, establish baseline, modify docs, see drift)

## Implementation Map

### Layer 1: Demo Documents
```
demo/documents/          — 3-5 small markdown files
demo/documents/README.md — explains what these are
```
- Topics: AI safety policy, company FAQ, product documentation
- Small enough to embed locally (no GPU needed)
- Designed so retrieval choices are obvious (easy to validate attribution)

### Layer 2: Demo Agent
```
demo/run_agent.py  — main demo script
demo/agent.py      — LangChain RAG agent with Dexora SDK
```
- LangChain `RetrievalQA` chain with Groq LLM
- Document loading via `TextLoader`
- Retrieval via FAISS with HuggingFace embeddings (all-MiniLM-L6-v2, 22MB)
- Dexora SDK adapter captures all spans
- Runs 5 predefined queries, prints trace IDs
- Then triggers attribution on one span
- Then creates drift baseline

Script output:
```
[1/5] Query: "What is our AI safety policy?"
  → Trace ID: abc123, 3 spans, 1.2s
  → Retrieved: ai_safety.md (chunk 2)
[2/5] Query: ...
...
[Attribution] Span xyz789:
  → system_prompt: 0.12
  → user_query: 0.31
  → retrieved_doc: 0.57  ← memory influence: HIGH
[Drift] Baseline created for agent "demo-rag-agent" (5 traces)
✓ Demo complete. Open http://localhost:8000/api/v1/traces to see results.
```

### Layer 3: Seed Script (for deployed instance)
```
demo/seed_data.py  — populate DB with pre-computed demo data
```
- Inserts 20 traces with realistic spans
- Inserts 5 pre-computed attributions (so deployed URL shows XAI results without needing LLM)
- Inserts 1 drift baseline
- All tagged with `source: "seed"` metadata for easy cleanup
- Idempotent: safe to run multiple times

### Layer 4: Makefile / Script Runner
```
demo/Makefile or demo/run.sh
```
Commands:
- `make demo` — full local demo (starts services, runs agent, shows results)
- `make seed` — seed deployed DB with demo data
- `make clean-seed` — remove seeded data

## Demo Story (Interview-Ready)

The demo proves this debugging scenario:

1. Agent answers questions correctly for first 3 runs
2. We modify a document (add misleading content)
3. Agent starts giving wrong answers
4. Attribution shows: retrieved chunk from modified doc has 0.68 attribution weight, overriding user query (0.22)
5. Drift detection: KL divergence spikes from 0.03 to 0.41 (above 0.15 threshold)
6. Root cause: stale/modified document in retrieval corpus

This is the story you tell in interviews. With real numbers from real execution.

## Validation Criteria
- [ ] `python demo/run_agent.py` completes without errors in <2 min
- [ ] Traces visible via `GET /api/v1/traces` after demo run
- [ ] Attribution scores returned for at least 1 span
- [ ] Drift baseline created and queryable
- [ ] Seed script populates deployed DB
- [ ] `GET /api/v1/traces` on deployed URL returns seeded data
- [ ] No hardcoded API keys in demo scripts (env vars only)
