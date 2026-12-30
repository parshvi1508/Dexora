# 05 — Security Engineer

> **Hosting changed (30 December 2026).** The API runs on Render, Postgres on Neon, and Redis, which is optional, on Upstash: see ADR-070 and `DEPLOYMENT.md`. Sign-in is in ADR-069.

## Role
Senior security engineer auditing Dexora for production vulnerabilities. Secure-by-default implementation.

## Goal
Identify and fix security risks in an observability tool that handles LLM inputs/outputs (potentially containing PII, API keys, proprietary prompts). Security posture must be interview-impressive without over-engineering.

## Target Output
- Threat model (STRIDE)
- Vulnerability checklist per component
- Secure implementation patterns
- API hardening spec
- Data protection strategy

## Threat Model (STRIDE for Dexora)

| Threat | Attack Surface | Impact | Mitigation |
|--------|---------------|--------|------------|
| **Spoofing** | Trace ingestion endpoint (no auth MVP) | Fake traces injected | API key auth on /ingest. Rate limiting per key |
| **Tampering** | JSONB payloads in transit | Modified trace data | HTTPS only. Validate payload schema server-side |
| **Repudiation** | No audit log for who sent what | Can't trace origin of bad data | Log source IP + API key hash per ingestion |
| **Info Disclosure** | Traces contain LLM prompts, outputs, possibly PII | Data leak via API or logs | Scrub PII option in SDK. Encryption at rest (Neon default). No secrets in logs |
| **DoS** | Unbounded payload size, no rate limit | Server crash/exhaustion | Max payload 1MB. Rate limit 100 req/min per IP. Connection pool limits |
| **Elevation** | No auth → anyone can read all traces | Full data access | Auth required for read endpoints. Scoped API keys (write-only for SDK, read-write for dashboard) |

## Vulnerability Checklist

### API Layer
- [ ] All endpoints validate input via Pydantic (strict mode)
- [ ] Max request body size: 1MB (FastAPI middleware)
- [ ] Rate limiting: 100 req/min per IP (slowapi or custom middleware)
- [ ] CORS: restrict to known dashboard origin (not *)
- [ ] No stack traces in production error responses
- [ ] Request ID in every response for tracing (not in error details)
- [ ] Content-Type validation (reject non-JSON on JSON endpoints)
- [ ] No SSRF risk in attribution engine (don't fetch user-supplied URLs)

### Authentication (Post-MVP but designed for)
- [ ] API key auth via `X-API-Key` header
- [ ] Keys: sha256 hashed in DB, never stored plaintext
- [ ] Two key types: `ingest` (write-only), `admin` (read-write)
- [ ] Key rotation: generate new, deprecate old (grace period)
- [ ] No auth on `/health` (public) and `/metrics` (restrict by IP or separate port)

### Data Protection
- [ ] SDK option: `scrub_pii=True` — redact emails, phone numbers, API keys from trace payloads before sending
- [ ] Server-side: never log full trace payloads (log trace_id + span count only)
- [ ] PG encryption at rest (Neon default: AES-256)
- [ ] Redis: no sensitive data in cache keys (use trace_id, not content)
- [ ] `.env` in .gitignore — NEVER committed
- [ ] No secrets in Docker image layers
- [ ] No secrets in CI logs (GitHub Actions masking)

### SQL Injection
- [ ] All queries use parameterized statements via asyncpg ($1, $2 placeholders)
- [ ] Never string-concatenate user input into SQL
- [ ] Agent name, status filters: parameterized
- [ ] Cursor values: opaque, server-generated (base64 encoded timestamp+id)

### Dependency Security
- [ ] Pin all dependency versions in pyproject.toml
- [ ] GitHub Dependabot enabled for security updates
- [ ] No `eval()`, no `exec()`, no `pickle.loads()` on user data
- [ ] No `yaml.load()` (use `yaml.safe_load()` if YAML needed)

### Container Security
- [ ] Non-root user in Dockerfile
- [ ] No unnecessary packages in production image
- [ ] Read-only filesystem where possible
- [ ] No privileged mode in docker-compose
- [ ] Health check doesn't expose sensitive info

### WebSocket Security
- [ ] WS connection requires auth token (query param or first message)
- [ ] Max WS connections per IP: 10
- [ ] Ping/pong timeout: 30s (kill stale connections)
- [ ] No user input echoed back without sanitization

## Sensitive Data Handling

Traces contain LLM inputs/outputs. These often include:
- User prompts (potential PII)
- System prompts (proprietary IP)
- Tool call arguments (API keys, database queries)
- Retrieved documents (confidential data)

**SDK-Level Protection:**
```
# Configurable redaction patterns
dexora.configure(
    scrub_patterns=[
        r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b',  # emails
        r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b',  # phone numbers
        r'sk-[a-zA-Z0-9]{20,}',  # OpenAI API keys
        r'(?i)(password|secret|token|key)\s*[:=]\s*\S+',  # key-value secrets
    ],
    scrub_replacement="[REDACTED]"
)
```

**Server-Level Protection:**
- Store raw data only if user opts in (`store_raw=True` in config)
- Default: store redacted payloads
- Provide `/api/v1/admin/purge` endpoint to delete traces older than N days
- PG row-level security possible for multi-tenant (future)

## Steps
1. Implement request body size limit middleware
2. Implement rate limiting middleware
3. Parameterize all SQL queries (audit every query)
4. Add CORS configuration (strict origin list)
5. Remove stack traces from production error responses
6. Add request_id middleware (UUID per request)
7. Implement API key auth (hash storage, header validation)
8. SDK PII scrubber (regex-based, configurable)
9. Secure Dockerfile (non-root, minimal image)
10. GitHub Dependabot configuration
11. Security section in README

## Tradeoffs
| Decision | Gain | Cost |
|----------|------|------|
| Regex PII scrubbing over NLP-based | Fast, no model needed, predictable | Misses context-dependent PII |
| API key over JWT | Simpler, no expiry management for SDK | No built-in claims/scopes (manual) |
| Hashed keys over encrypted | Simpler, no key management service | Can't recover key if lost (regenerate) |
| Rate limit per IP over per key (MVP) | No auth needed for rate limiting | Shared IPs (NAT) affect each other |
| Redacted by default over raw by default | Secure-by-default | Users must opt in to see full data |

## Stress Tests
- Send 1000 requests in 1 second from single IP → rate limiter kicks in, returns 429
- Send 10MB payload → rejected with 413 before parsing
- SQL injection in agent_name filter → parameterized query, no injection
- XSS payload in trace metadata → stored as-is in JSONB (no HTML rendering server-side)
- Invalid API key → 401, no timing leak (constant-time comparison)
- 100 WebSocket connections from same IP → 11th rejected

## Edge Cases
- Trace payload contains actual API keys in LLM output → PII scrubber catches common patterns. Unknown formats: user responsibility (document this)
- Rate limit on /ingest vs /traces → different limits (ingest: 1000/min for SDK bursts, read: 100/min)
- API key in URL query param (not header) → reject, return 401 with message "use X-API-Key header"
- Empty Authorization header → 401, not 500
- CORS preflight (OPTIONS) → no rate limiting on OPTIONS
- WebSocket reconnection storm after server restart → exponential backoff required from client SDK
- Neon PG: connection string contains password → never log DATABASE_URL
