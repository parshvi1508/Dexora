-- Migration 003: Allow attention_fallback method in attributions
-- PerturbationEngine falls back when AttentionEngine unavailable

ALTER TABLE attributions DROP CONSTRAINT IF EXISTS attributions_method_check;
ALTER TABLE attributions ADD CONSTRAINT attributions_method_check
    CHECK (method IN ('attention', 'perturbation', 'attention_fallback'));
