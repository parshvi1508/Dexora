# ADR-009: OOP Design Patterns

**Status**: Holds, except for the attribution engines, which ADR-073 removed.

## Context
Codebase needs extensibility without coupling. Multiple engines, emitters, storage backends.

## Decision
Five patterns: Strategy, Repository, Factory, Observer, Decorator.

## Layers
- **Strategy**: AttributionEngine ABC (Perturbation/Attention), Emitter ABC (HTTP/Redis)
- **Repository**: DatabasePool wraps asyncpg, single interface for all DB ops
- **Factory**: create_app() for FastAPI, get_engine() for attribution, _get_clf() for router
- **Observer**: Redis pub/sub + WebSocket ConnectionManager for trace events
- **Decorator**: @trace for SDK instrumentation, @retry for task resilience

## Edge Cases
- New engine type: implement ABC, register in factory, zero changes elsewhere
- New emitter: implement Emitter ABC, pass to DexoraClient constructor
- Pattern bloat: each pattern earns its place (no AbstractSingletonFactoryBean)

| Gain | Cost |
|------|------|
| Loose coupling between components | ABC overhead (minimal) |
| Easy testing via mock injection | Indirection for simple cases |
| New backends without core changes | Must follow interface contracts |
