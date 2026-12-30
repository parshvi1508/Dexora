# Decisions

Each file records one decision, its alternatives and its costs. Old files keep their reasoning. When a decision changes, a note at the top says what replaced it.

**What runs today:** FastAPI on Render, PostgreSQL on Neon, Redis on Upstash when it is configured ([ADR-070](ADR-070-hosting-render-neon-upstash.md)).

The numbers 038 to 062 were set aside for decisions that were never written as files.

| Record | Decision | Status |
|---|---|---|
| [ADR-001](ADR-001-postgresql-over-sqlite.md) | PostgreSQL over SQLite | Holds |
| [ADR-002](ADR-002-redis-pubsub-over-celery.md) | Redis Pub/Sub over Celery | Updated |
| [ADR-003](ADR-003-asyncio-over-celery-workers.md) | asyncio over Celery Workers | Holds |
| [ADR-004](ADR-004-xai-computation-strategy.md) | XAI Computation Strategy (Dual Path) | Replaced by ADR-068 and ADR-073 |
| [ADR-005](ADR-005-otel-compatible-not-dependent.md) | OTel-Compatible, Not Dependent | Holds |
| [ADR-006](ADR-006-asyncpg-over-orm.md) | asyncpg over ORM | Holds |
| [ADR-007](ADR-007-jsonb-for-trace-payloads.md) | JSONB for Trace Payloads | Holds |
| [ADR-008](ADR-008-no-timescaledb.md) | No TimescaleDB | Holds |
| [ADR-009](ADR-009-oop-design-patterns.md) | OOP Design Patterns | Partly replaced by ADR-073 |
| [ADR-010](ADR-010-caching-strategy.md) | 3-Tier Caching Strategy | Updated |
| [ADR-011](ADR-011-sdk-overhead-budget.md) | SDK Overhead Budget (<1ms) | Holds |
| [ADR-012](ADR-012-error-handling-strategy.md) | Error Handling Strategy | Holds |
| [ADR-013](ADR-013-testing-strategy.md) | Testing Strategy (3-Tier) | Partly replaced by ADR-073 |
| [ADR-014](ADR-014-orjson-over-stdlib-json.md) | orjson over stdlib json | Holds |
| [ADR-015](ADR-015-cursor-pagination-over-offset.md) | Cursor Pagination over Offset | Holds |
| [ADR-016](ADR-016-batch-inserts-executemany.md) | Batch Inserts via executemany | Holds |
| [ADR-017](ADR-017-gzip-timing-middleware.md) | GZip Compression + Request Timing Middleware | Holds |
| [ADR-018](ADR-018-connection-pool-tuning.md) | Connection Pool Tuning (min=5, max=20) | Holds |
| [ADR-019](ADR-019-devops-architecture.md) | DevOps Architecture Decisions | Partly replaced by ADR-070 |
| [ADR-020](ADR-020-perturbation-over-attention-default.md) | Perturbation as Default Attribution Method | Replaced by ADR-068 and ADR-073 |
| [ADR-021](ADR-021-rule-based-router-over-ml-classifier.md) | Rule-Based Router Over Trained ML Classifier | Holds |
| [ADR-022](ADR-022-memory-influence-score.md) | Memory Influence Score for RAG Attribution | Holds |
| [ADR-023](ADR-023-kl-divergence-for-drift.md) | KL Divergence Over JS Divergence for Drift Detection | Holds |
| [ADR-024](ADR-024-http-primary-ringbuf-fallback.md) | HTTP Primary Transport with Ring Buffer Fallback | Holds |
| [ADR-025](ADR-025-contextvars-over-threadlocal.md) | contextvars over Thread-Local for Span Context | Holds |
| [ADR-026](ADR-026-redis-list-for-dlq.md) | Redis LIST for Dead-Letter Queue | Holds |
| [ADR-027](ADR-027-sampling-heuristic-for-auto-attribution.md) | Sampling Heuristic for Auto-Attribution | Holds |
| [ADR-028](ADR-028-batch-emit-over-single-trace.md) | Batch Emission over Single-Trace Emission | Holds |
| [ADR-029](ADR-029-qa-testing-architecture.md) | QA & Testing Architecture | Partly replaced by ADR-073 |
| [ADR-030](ADR-030-websocket-event-protocol.md) | WebSocket Event Protocol Over Polling | Holds |
| [ADR-031](ADR-031-heatmap-color-scale.md) | Sequential Single-Hue Color Scale for Attribution Heatmap | Holds |
| [ADR-032](ADR-032-vanilla-frontend-no-framework.md) | Vanilla HTML/JS Frontend for MVP Dashboard | Holds |
| [ADR-033](ADR-033-attention-confidence-scoring.md) | Attention Attribution Confidence Scoring | Holds |
| [ADR-034](ADR-034-llm-span-only-export.md) | Export Only LLM Spans for Attention Attribution | Holds |
| [ADR-035](ADR-035-rag-segment-decomposition.md) | RAG Prompt Segment Decomposition | Holds |
| [ADR-036](ADR-036-vanilla-frontend-with-spa-routing.md) | Vanilla JS Frontend with SPA Routing | Holds |
| [ADR-037](ADR-037-cloud-deployment-strategy.md) | Cloud Deployment Strategy (Free Tier) | Replaced by ADR-070 |
| [ADR-063](ADR-063-redis-streams-for-trace-dispatch.md) | Redis Streams for Trace Processor Dispatch | Updated by ADR-075 |
| [ADR-064](ADR-064-otel-export-bridge-split.md) | Split OTel Compatibility into a Zero-Dep Export Path and an Optional Bridge | Holds |
| [ADR-065](ADR-065-failure-replay-bundle.md) | Failure Replay as a Serialized Bundle, Not a Live Re-Run | Holds |
| [ADR-066](ADR-066-self-observability-in-process.md) | In-Process Self-Observability, Not Redis-Backed | Holds |
| [ADR-067](ADR-067-tenant-id-column-not-tenants-table.md) | tenant_id Column over Separate Tenants Table | Updated by ADR-069 |
| [ADR-068](ADR-068-replay-on-the-same-model.md) | Why? repeats the call on the same model | Updated by ADR-071 |
| [ADR-069](ADR-069-github-sign-in-and-guest-demo.md) | GitHub sign-in, sessions as expiring keys, and a guest demo | Updated by ADR-074 |
| [ADR-070](ADR-070-hosting-render-neon-upstash.md) | Hosting on Render, Neon and Upstash | Holds |
| [ADR-071](ADR-071-blame-only-beyond-chance.md) | Blame a part only when chance is an unlikely reason | Updated by ADR-076 |
| [ADR-072](ADR-072-sentences-and-focus.md) | Split at sentences, then narrow a cause down | Holds |
| [ADR-073](ADR-073-remove-the-first-engine.md) | Remove the first attribution engine and unused files | Holds |
| [ADR-074](ADR-074-shared-workspaces.md) | Shared workspaces with invites and three roles | Holds |
| [ADR-075](ADR-075-one-queue-for-explanations.md) | One queue for explanations, and Redis Streams in front of it | Holds |
| [ADR-076](ADR-076-same-answer-and-wording.md) | Other words are not another decision | Holds |
| [ADR-077](ADR-077-what-dexora-is-for.md) | For agents that act, through the coding agent | Holds |
| [ADR-078](ADR-078-try-a-prompt.md) | Try and fix a prompt on the page | Holds |
