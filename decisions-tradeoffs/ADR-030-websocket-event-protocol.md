# ADR-030: WebSocket Event Protocol Over Polling

## Context
Frontend needs real-time updates for trace ingestion, attribution completion, and drift alerts. Options: polling (simple, wasteful), SSE (one-direction, proxy-friendly), or WebSocket (bidirectional, low latency).

## Decision
WebSocket with structured JSON envelope. Redis pub/sub bridges backend events to connected clients. Already implemented in `dexora/server/api/traces.py`.

## Rationale
- **Polling**: 1-second poll on 4 views = 240 req/min per user. Kills free-tier rate limits
- **SSE**: Simpler but no client→server messages. Can't send subscription filters later
- **WebSocket**: One persistent connection per client. Redis pub/sub already exists (ADR-002). Natural fit

Event envelope: `{"event": "<channel>", "data": {...}, "timestamp": "ISO-8601"}`. Three channels: `trace:new`, `attribution:ready`, `drift:alert`.

Auth via `?token=` query param (WebSocket headers unreliable across browsers). Token validated against `api_keys` table on connect.

## Tradeoffs

| Decision | Chosen | Alternative | Why |
|----------|--------|-------------|-----|
| Transport | WebSocket | SSE | Bidirectional needed for future subscription filters |
| Auth | Query param token | Cookie | Cookies need CORS config; token matches existing API key model |
| Reconnect | Client-side exponential backoff | Server push | Server can't push to disconnected clients; client owns retry |
| Scaling | In-memory conn list | Redis-backed registry | Single-process sufficient for MVP; upgrade path documented in SPEC 13 |

## Related
- ADR-002: Redis pub/sub for event dispatch
- SPEC 13: Real-Time WebSocket Streaming
