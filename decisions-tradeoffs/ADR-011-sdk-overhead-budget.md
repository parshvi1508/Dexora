# ADR-011: SDK Overhead Budget (<1ms)

## Context
SDK @trace decorator wraps user code. Overhead must be imperceptible. SPEC 02 target: <1ms per call.

## Decision
Overhead budget: SpanContext creation (~0.1ms) + contextvars propagation (~0.05ms) + buffer append (~0.05ms) + flush scheduling (~0.01ms) = <0.3ms typical.

## Layers
- **SpanContext**: dataclass with __slots__, uuid4().hex (fast), time.perf_counter() (monotonic)
- **Propagation**: contextvars (stdlib, zero-copy, async-safe)
- **Buffer**: RingBuffer with threading.Lock (fast path: single append)
- **Flush**: Threshold-based (10 traces) + interval-based (1s), async fire-and-forget

## Edge Cases
- Sync function traced: same path, no event loop overhead
- Nested traces: parent detection via contextvars, no tree traversal
- Buffer full: circular overwrite, oldest trace lost (bounded memory)
- Flush failure: re-buffer items, retry on next flush cycle
- No running loop: _try_flush() silently skips (sync context)

| Gain | Cost |
|------|------|
| <1ms overhead (target 0.3ms) | No guaranteed delivery |
| Thread-safe buffer | Lock contention under extreme concurrency |
| Async flush | Traces buffered until flush threshold/interval |

## Space-Time Tradeoff
RingBuffer: O(1) append, O(n) drain. Fixed memory (capacity * ~2KB per trace). Circular overwrite = bounded memory, acceptable data loss vs blocking user code.
