-- Migration 009: explanations by counterfactual runs (SPEC 25)
-- details holds what the scores alone cannot say: the model, the unchanged runs, and the reason
-- when a step could not be explained.

ALTER TABLE attributions ADD COLUMN IF NOT EXISTS details JSONB;

ALTER TABLE attributions DROP CONSTRAINT IF EXISTS attributions_method_check;
ALTER TABLE attributions ADD CONSTRAINT attributions_method_check
    CHECK (method IN (
        'attention',
        'perturbation',
        'attention_fallback',
        'integrated_gradients',
        'attention_rollout',
        'counterfactual'
    ));

-- Drift reads the last runs of one agent.
CREATE INDEX IF NOT EXISTS idx_traces_tenant_agent_started
    ON traces (tenant_id, agent_name, started_at DESC);
