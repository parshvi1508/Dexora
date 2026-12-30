-- Migration 010: sign-in, model keys, demo runs and saved tests (SPEC 26, ADR-069)

CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    github_id BIGINT NOT NULL UNIQUE,
    login TEXT NOT NULL,
    tenant_id TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A browser session is an API key that expires.
ALTER TABLE api_keys
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS is_session BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys (tenant_id);

-- The key a workspace explains its runs with. Encrypted with SECRET_KEY.
CREATE TABLE IF NOT EXISTS model_keys (
    tenant_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    key_encrypted TEXT NOT NULL,
    key_hint TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Set only by the server for runs of its own demo agent, whose model calls it pays for.
ALTER TABLE traces ADD COLUMN IF NOT EXISTS is_demo BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS daily_usage (
    day DATE NOT NULL DEFAULT current_date,
    tenant_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount BIGINT NOT NULL,
    PRIMARY KEY (day, tenant_id, kind)
);

CREATE TABLE IF NOT EXISTS decision_tests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    call JSONB NOT NULL,
    removed JSONB NOT NULL DEFAULT '[]',
    expect JSONB NOT NULL,
    is_demo BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_result JSONB,
    last_run_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_decision_tests_tenant ON decision_tests (tenant_id, created_at DESC);
