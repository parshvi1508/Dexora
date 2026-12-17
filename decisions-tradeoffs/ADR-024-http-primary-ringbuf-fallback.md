# ADR-024: HTTP Primary Transport with Ring Buffer Fallback

## Context
SDK needs to emit traces to server. Options: Redis direct publish, HTTP POST, or dual-path.

## Decision
HTTP POST as primary transport. In-memory ring buffer (deque) activates on HTTP failure, replays on recovery.

## Rationale
- HTTP = simpler SDK setup (no Redis needed in user's env)
- Ring buffer = zero I/O overhead, O(1) append, fixed ~2MB memory cap
- Lost on process crash — acceptable for observability data (not transactional)

| Gain | Cost |
|------|------|
| No Redis dependency for SDK users | Slightly higher latency than direct Redis |
| Zero disk I/O on failure path | Data lost on hard process crash |
| Fixed memory (1024 * ~2KB = ~2MB) | Oldest traces dropped when buffer full |
