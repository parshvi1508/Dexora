-- Migration 011: explanations survive a restart, and the demo keeps one real run (SPEC 26)

-- One row per explanation that is asked for or running. It is deleted when the result is stored.
CREATE TABLE IF NOT EXISTS why_jobs (
    span_id UUID PRIMARY KEY REFERENCES spans(id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Set while a server works on it, which renews locked_at. An old one means that it died.
    locked_by UUID,
    locked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_why_jobs_tenant ON why_jobs (tenant_id);

-- The last run of the demo agent whose cause was found. At most one row.
CREATE TABLE IF NOT EXISTS demo_recording (
    id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    trace JSONB NOT NULL,
    explanation JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL
);
