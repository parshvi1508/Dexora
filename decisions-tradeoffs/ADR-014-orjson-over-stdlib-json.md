# ADR-014: orjson over stdlib json

## Context
JSON serialization in hot paths: trace ingestion, cache read/write, JSONB column encoding. stdlib json is 5-10x slower than orjson.

## Decision
orjson everywhere. stdlib json removed from all production code.

## Layers
- **Ingestion**: orjson.dumps() for JSONB column encoding before INSERT
- **Cache**: orjson.dumps()/loads() for Redis get/set
- **Response**: FastAPI ORJSONResponse as default response class
- **SDK**: orjson in emitters for payload serialization

## Edge Cases
- Non-serializable types: orjson default=str fallback handles datetime, UUID, Decimal
- bytes vs str: orjson.dumps() returns bytes, .decode() where Redis needs str
- Large payloads: orjson handles 1MB+ payloads without streaming (acceptable for trace size)

| Gain | Cost |
|------|------|
| 5-10x faster JSON serialization | Extra dependency (orjson, C extension) |
| ORJSONResponse: faster API responses | Must .decode() for string contexts |
| Consistent serialization everywhere | No pretty-printing (irrelevant for API) |

## Space-Time Tradeoff
orjson binary: ~2MB wheel. Time saved: ~40ms/1000 traces at ingestion. Clear win for hot path.
