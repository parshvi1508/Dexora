# ADR-073: Remove the first attribution engine and unused files

**Status**: Accepted (30 December 2026). Replaces ADR-004 and ADR-020.

## Context
ADR-068 replaced the first engine but kept it "for benchmarks". Those benchmarks only measured the old engine. Two engines, two clients and settings without effect made the code harder to read, and people asked which one is real.

## Decision
Removed:
- `engines/xai.py`, `engines/embedder.py`, the old half of `llm_client.py`, their unit tests, and `tests/synthetic`, which scored only that engine
- The settings `LLM_PROVIDER`, `USE_EMBEDDINGS` and `XAI_LLM_MAX_TOKENS`. A server that still sets them starts as before
- `railway.json`, its deploy job, and `frontend/_headers`. Neither host was ever used (ADR-070)
- The original artwork, about 74 MB. The site uses the small copies in `assets/web`

Kept: the import and export of attention scores for Kaggle (ADR-033 to ADR-035). It is part of the blueprint and does not depend on the old engine.

## Alternatives
- **Keep it behind a setting**: nobody would turn on an engine that explains another model.
- **Move it to an archive folder**: the git history already is one.

## Trade-offs
- The memory influence score (ADR-022) now lives in `why.py`, with the same rules.
- Clones do not get smaller, because the artwork stays in the history. Rewriting the history would break every existing clone.
