-- Migration 006: v1 hallucination checks and trace ownership
-- See SPECS/24_V1_CONTRACT.md

-- The key that created a trace is the only one allowed to update it.
ALTER TABLE traces
    ADD COLUMN IF NOT EXISTS owner_key_id UUID REFERENCES api_keys(id) ON DELETE SET NULL;

-- One row per trace: both the durable job queue and the stored result.
CREATE TABLE IF NOT EXISTS hallucination_checks (
    trace_id UUID PRIMARY KEY REFERENCES traces(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'error', 'skipped')),
    verdict TEXT
        CHECK (verdict IN ('supported', 'unsupported', 'unverified', 'no_claims')),
    faithfulness FLOAT,
    claims JSONB NOT NULL DEFAULT '[]',
    question TEXT,
    answer TEXT,
    error TEXT,
    judge_model TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    alert_status TEXT CHECK (alert_status IN ('pending', 'sent', 'failed')),
    alert_attempts INTEGER NOT NULL DEFAULT 0,
    alert_next_at TIMESTAMPTZ,
    -- A score may only exist for a finished check.
    CONSTRAINT score_only_when_completed
        CHECK (status = 'completed' OR (verdict IS NULL AND faithfulness IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_checks_queue
    ON hallucination_checks (next_attempt_at)
    WHERE status IN ('pending', 'running');
CREATE INDEX IF NOT EXISTS idx_checks_alerts
    ON hallucination_checks (alert_next_at)
    WHERE alert_status = 'pending';
CREATE INDEX IF NOT EXISTS idx_checks_created
    ON hallucination_checks (created_at DESC, trace_id DESC);
CREATE INDEX IF NOT EXISTS idx_checks_verdict
    ON hallucination_checks (verdict, created_at DESC);
