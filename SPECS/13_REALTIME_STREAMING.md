# 13 — Real-Time WebSocket Streaming

## Role
Systems engineer extending Dexora's existing WebSocket infrastructure into a production-grade real-time streaming layer for trace events, attribution results, and drift alerts.

## Goal
Document and harden the existing WebSocket implementation (`/ws/traces`), define the event protocol, add frontend subscription patterns, and specify upgrade paths for scaling.

## Current State (Already Built)
Backend WebSocket infrastructure exists in `dexora/server/api/traces.py`:
- `ConnectionManager` class with connect/disconnect/broadcast
- Redis pub/sub subscriber loop on channels: `trace:new`, `attribution:ready`, `drift:alert`
- `/ws/traces` endpoint with API key auth via `?token=` query param
- Connection limit per workspace (`ws_max_per_workspace=20`). Behind a proxy all clients share one IP
- Global connection cap (`ws_max_connections=100`)
- Auto-reconnect on Redis subscriber failure
- Graceful shutdown on app teardown

## What This Spec Adds

### 1. Event Protocol Specification

All WebSocket messages follow this envelope:
```json
{
  "event": "trace:new | attribution:ready | drift:alert",
  "data": { ... },
  "timestamp": "ISO-8601"
}
```

**Event: `trace:new`**
```json
{
  "event": "trace:new",
  "data": {
    "trace_id": "uuid",
    "agent_name": "string",
    "status": "success | error",
    "span_count": 3
  }
}
```

**Event: `attribution:ready`**
```json
{
  "event": "attribution:ready",
  "data": {
    "span_id": "uuid",
    "method": "perturbation | attention",
    "confidence": 0.87,
    "segment_count": 5
  }
}
```

**Event: `drift:alert`**
```json
{
  "event": "drift:alert",
  "data": {
    "agent_name": "string",
    "kl_divergence": 0.42,
    "threshold": 0.15,
    "triggered_at": "ISO-8601"
  }
}
```

### 2. Frontend Connection Pattern

```typescript
class DexoraSocket {
  private ws: WebSocket | null = null;
  private reconnectDelay = 1000;
  private maxDelay = 30000;

  connect(apiKey: string): void {
    const url = `${WS_BASE}/api/v1/ws/traces?token=${apiKey}`;
    this.ws = new WebSocket(url);
    this.ws.onmessage = (e) => this.dispatch(JSON.parse(e.data));
    this.ws.onclose = () => this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    setTimeout(() => this.connect(this.apiKey), this.reconnectDelay);
    this.reconnectDelay = Math.min(this.reconnectDelay * 2, this.maxDelay);
  }
}
```

### 3. Keepalive Protocol
- Client sends `"ping"` text frame every `ws_ping_interval` (30s default)
- Server timeout = `ws_ping_interval * 2` (60s)
- If no message received in timeout window → server disconnects client
- Already implemented in backend via `asyncio.wait_for`

### 4. Scaling Path (Future)
Current: single-process, in-memory connection list.
Upgrade path when needed:
- **Multi-process**: Replace in-memory `_conns` with Redis-backed connection registry
- **High fanout**: Use Redis Streams instead of Pub/Sub (backpressure, replay)
- **Filtered subscriptions**: Client sends subscription filter (`{"subscribe": ["trace:new"]}`)

## ADR Reference
- ADR-030: WebSocket event protocol over polling
- ADR-002: Redis pub/sub for event dispatch (existing)
- ADR-024: HTTP primary, ring buffer fallback (existing)

## Validation Criteria
- [ ] Frontend connects to `/ws/traces` with API key
- [ ] New traces appear in trace list without manual refresh
- [ ] Attribution completion triggers UI update on trace detail view
- [ ] Drift alerts show notification badge in real-time
- [ ] Connection auto-reconnects after network interruption
- [ ] Stale connections pruned after timeout
- [ ] <100 connections total cap enforced
