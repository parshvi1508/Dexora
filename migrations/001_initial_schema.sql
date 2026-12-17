-- Migration 001: Initial schema
-- Creates core tables for trace, span, attribution, and drift storage

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- Traces: one per agent run
CREATE TABLE IF NOT EXISTS traces (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'completed', 'failed')),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    metadata JSONB DEFAULT '{}',
    total_tokens INTEGER DEFAULT 0,
    total_cost_usd NUMERIC(10,6) DEFAULT 0,
    model_used TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Spans: individual steps within a trace
CREATE TABLE IF NOT EXISTS spans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trace_id UUID NOT NULL REFERENCES traces(id) ON DELETE CASCADE,
    parent_span_id UUID REFERENCES spans(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    span_type TEXT NOT NULL
        CHECK (span_type IN ('llm_call', 'tool_call', 'retrieval', 'chain')),
    started_at TIMESTAMPTZ NOT NULL,
    ended_at TIMESTAMPTZ,
    input_data JSONB,
    output_data JSONB,
    tokens_used INTEGER,
    model TEXT,
    metadata JSONB DEFAULT '{}'
);

-- Attributions: XAI scores linked to spans
CREATE TABLE IF NOT EXISTS attributions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    span_id UUID NOT NULL REFERENCES spans(id) ON DELETE CASCADE,
    method TEXT NOT NULL
        CHECK (method IN ('attention', 'perturbation')),
    input_segments JSONB NOT NULL,
    scores JSONB NOT NULL,
    computed_at TIMESTAMPTZ DEFAULT now(),
    confidence FLOAT
);

-- Drift baselines
CREATE TABLE IF NOT EXISTS drift_baselines (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL UNIQUE,
    attribution_distribution JSONB NOT NULL,
    computed_at TIMESTAMPTZ DEFAULT now(),
    sample_count INTEGER NOT NULL
);

-- Drift alerts
CREATE TABLE IF NOT EXISTS drift_alerts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name TEXT NOT NULL,
    kl_divergence FLOAT NOT NULL,
    threshold FLOAT NOT NULL,
    triggered_at TIMESTAMPTZ DEFAULT now(),
    resolved_at TIMESTAMPTZ,
    details JSONB
);

-- Indexes for query performance
CREATE INDEX IF NOT EXISTS idx_traces_agent ON traces(agent_name);
CREATE INDEX IF NOT EXISTS idx_traces_started ON traces(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_status ON traces(status);
CREATE INDEX IF NOT EXISTS idx_spans_trace_id ON spans(trace_id);
CREATE INDEX IF NOT EXISTS idx_spans_type ON spans(span_type);
CREATE INDEX IF NOT EXISTS idx_spans_started ON spans(started_at);
CREATE INDEX IF NOT EXISTS idx_attributions_span ON attributions(span_id);
CREATE INDEX IF NOT EXISTS idx_drift_alerts_agent ON drift_alerts(agent_name);
CREATE INDEX IF NOT EXISTS idx_drift_alerts_triggered ON drift_alerts(triggered_at DESC);
