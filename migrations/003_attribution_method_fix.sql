-- Migration 002: Allow 'attention_fallback' method in attributions
-- Engine writes this when attention falls back to perturbation

ALTER TABLE attributions DROP CONSTRAINT IF EXISTS attributions_method_check;
ALTER TABLE attributions ADD CONSTRAINT attributions_method_check
    CHECK (method IN ('attention', 'perturbation', 'attention_fallback'));
