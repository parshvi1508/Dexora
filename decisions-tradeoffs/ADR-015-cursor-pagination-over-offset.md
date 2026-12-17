# ADR-015: Cursor Pagination over Offset

## Context
Offset pagination: `OFFSET N` scans N rows before returning results. O(N) per page. Cursor pagination: `WHERE (col, id) < (val, val)` uses index. O(1) per page.

## Decision
Cursor-based pagination on (started_at DESC, id DESC). No offset.

## Layers
- **Cursor**: Encoded as trace UUID. Client passes `?cursor=<uuid>` for next page.
- **Query**: `WHERE (started_at, id) < (SELECT started_at FROM traces WHERE id=$cursor)` hits B-tree index
- **Response**: `next_cursor` field in TraceListResponse. Null when no more pages.

## Edge Cases
- First page (no cursor): ORDER BY started_at DESC LIMIT N
- Deleted cursor trace: subquery returns NULL, WHERE clause matches nothing, empty page
- Concurrent inserts: new traces appear on next page fetch (acceptable eventual consistency)
- Jump to page N: not possible. Tradeoff accepted per SPEC 02.

| Gain | Cost |
|------|------|
| O(1) page fetch regardless of depth | No random page access |
| Consistent performance at 10K+ rows | Client must track cursor |
| Index-only scan | Slightly more complex query |

## Space-Time Tradeoff
Offset: simple query, O(N) time. Cursor: complex query, O(1) time. At 10K rows, offset page 100 scans 5000 rows. Cursor scans 0. Clear win.
