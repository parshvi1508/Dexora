-- Migration 008: tenant isolation
-- Every row belongs to the tenant of the API key that wrote it. Existing rows become 'default'.
-- See decisions-tradeoffs/ADR-067.

ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE traces ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE spans ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE hallucination_checks ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE drift_alerts ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';
ALTER TABLE drift_baselines ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default';

-- Two tenants may use the same agent name.
ALTER TABLE drift_baselines DROP CONSTRAINT IF EXISTS drift_baselines_agent_name_key;
CREATE UNIQUE INDEX IF NOT EXISTS idx_drift_baselines_tenant_agent
    ON drift_baselines (tenant_id, agent_name);

CREATE INDEX IF NOT EXISTS idx_traces_tenant_started
    ON traces (tenant_id, started_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_checks_tenant_created
    ON hallucination_checks (tenant_id, created_at DESC, trace_id DESC);
-- Answers the per-result counts of the Checks page without reading the table.
CREATE INDEX IF NOT EXISTS idx_checks_tenant_counts
    ON hallucination_checks (tenant_id, status, verdict);
