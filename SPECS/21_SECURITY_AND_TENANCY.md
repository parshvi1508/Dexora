# 21 — Security, Privacy, Multi-Tenancy

## Status
Built, in a simpler form than planned below: a `tenant_id` column instead of a `projects` table (migration 008, ADR-067), SHA-256 of 256-bit random keys instead of bcrypt, and isolation of every endpoint, cache key and live event. Another tenant's data answers 404, not 403, so ids do not leak.

User accounts: GitHub sign-in came with SPEC 26 (ADR-069).

Not built: chat sessions, roles, per-tenant redaction and retention, audit log, prompt-injection score, NER.

## Role
Security engineer turning Dexora from "one admin key sees everything" into something a 10-person startup can actually install without a compliance team saying no.

## Goal
Fix all 8 security gaps on free tier. Multi-tenant via `projects`. API keys hashed. Per-project redaction. R2 SSE. Audit log. Prompt-injection score. Keep it < 400 LOC of new code.

## Target Output
- `migrations/006_projects_and_security.sql`
- `dexora/server/core/auth.py` — rewrite for bcrypt + project scope
- `dexora/server/core/redaction.py` (~120 LOC) — per-project policy engine
- `dexora/server/core/audit.py` (~60 LOC) — admin-read audit middleware
- `dexora/server/engines/injection.py` (~100 LOC) — prompt-injection detector
- `dexora/sdk/scrubber.py` — add optional spaCy NER layer (soft dep)
- Tests: `tests/unit/test_auth_projects.py`, `test_redaction.py`, `test_injection.py`, `test_audit.py`

## Schema
```sql
CREATE TABLE projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    redaction_policy JSONB NOT NULL DEFAULT '{}',
    r2_region TEXT DEFAULT 'auto',
    retention_days INT DEFAULT 30
);

ALTER TABLE api_keys
    ADD COLUMN project_id UUID REFERENCES projects(id) ON DELETE CASCADE,
    ADD COLUMN key_hash TEXT,
    ADD COLUMN key_prefix TEXT,
    ADD COLUMN scopes TEXT[] NOT NULL DEFAULT ARRAY['ingest'];
CREATE INDEX idx_api_keys_prefix ON api_keys (key_prefix);

ALTER TABLE traces ADD COLUMN project_id UUID REFERENCES projects(id) ON DELETE CASCADE;
CREATE INDEX idx_traces_project ON traces (project_id, started_at DESC);

CREATE TABLE audit_log (
    id BIGSERIAL PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    project_id UUID,
    actor_key_prefix TEXT,
    action TEXT NOT NULL,
    resource TEXT,
    ip INET,
    request_id TEXT
);
CREATE INDEX idx_audit_project_at ON audit_log (project_id, at DESC);
```

## Auth rewrite
- API key format `dxr_<prefix8>_<secret32>`; store `bcrypt(secret32)` + `prefix8` only
- Lookup: WHERE `key_prefix = $1` → bcrypt compare secret → scopes + project_id
- Verify cached 60 s in memory to skip bcrypt on hot paths
- Every write/read scoped by `project_id` from the key
- Legacy `DEXORA_ADMIN_KEY` still works for `/admin/*`, nothing else

## Redaction policy (per project)
```json
{
  "inputs": "redact_pii",
  "outputs": "store",
  "tool_results": "hash_only",
  "block_patterns": ["ssn", "medical_record_number"],
  "store_raw_on_hallucination": true
}
```
Applied in ingest before INSERT. `hash_only` stores SHA-256 and byte length, not raw text. `store_raw_on_hallucination` keeps full payload only when `hallucination_risk > 0.6` (SPEC 22).

## R2 server-side encryption
Add header on PUT:
```
x-amz-server-side-encryption: AES256
```
One line in `core/blob.py`. Free, Cloudflare-managed keys.

## Prompt-injection detector
Signal fusion:
1. Keyword score — substring hits from a curated list (`ignore previous`, `system:`, `pretend you are`, `<|im_start|>`, etc.) within retrieved segments
2. Attribution anomaly score — retrieved segment with attribution > 0.5 that was NOT the query answer
3. Perplexity jump score — retrieved text unusually high perplexity under a small model (Kaggle batch; cached)

Fused score `injection_risk ∈ [0, 1]`. Flag on span.metadata. Emit `injection:alert` WebSocket event at > 0.7.

## Audit middleware
Writes one row per admin-scope request (reads included). Columns above. Retention: 90 days via nightly task.

## PII scrubber: ML-NER layer
Add `spacy` as optional extra (`pip install dexora[ner]`). Default off; `scrubber = PIIScrubber(ner=True)` enables. spaCy `en_core_web_sm` is 12 MB, runs CPU in ~5 ms per 2 KB.

## Tradeoffs
| Gain | Cost |
|---|---|
| Multi-tenant unlocks compliance eval | +1 JOIN on every read; indexed project_id covers it |
| Bcrypt keys kill plain-text storage | 50 ms per unauthenticated call; 60 s cache fixes hot path |
| Per-project redaction | Config complexity; default policy is safe |
| R2 SSE | Zero latency cost; one header |
| Prompt-injection detector | Keyword list drift; attribution anomaly needs calibration |
| spaCy NER | +40 MB image if enabled; skip default |

## ADRs
- **New ADR-051**: Multi-tenant via projects + scoped keys. Reason: compliance eval; keep single admin key for self-host OSS case
- **New ADR-052**: Bcrypt keys with 8-char prefix index. Reason: plain-text is unacceptable; prefix lookup avoids full scan
- **New ADR-053**: Per-project redaction policy in JSONB. Reason: schema freedom per tenant without migrations
- **New ADR-054**: Prompt-injection score fuses keyword + attribution + perplexity. Reason: single-signal detectors miss novel attacks
- **New ADR-055**: R2 SSE-AES256 header on every PUT. Reason: free, zero-latency, unblocks EU eval
- **Amend ADR-005 / ADR-022**: redaction runs before scoring, so scores reflect redacted payloads
- **Amend SPEC 05**: this spec supersedes the earlier STRIDE table additions

## Metrics
- `audit_rows_per_day` gauge
- `injection_risk_p99` gauge
- `scrubber_pii_hits_total{kind}` counter
- `bcrypt_verify_duration_ms` histogram

## Milestone
Two projects, two API keys, cross-project read refused with 403, injection score fires on a known attack prompt, audit log shows the attempt.
