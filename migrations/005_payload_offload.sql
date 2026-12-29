-- Migration 005: Tiered payload storage
-- Small payloads stay inline in spans.input_data / output_data (JSONB).
-- Large payloads move to R2; spans.payload_url + payload_inline=false.
-- See SPECS/18_TIERED_STORAGE.md and ADR-042, ADR-043.

ALTER TABLE spans
    ADD COLUMN IF NOT EXISTS payload_url TEXT,
    ADD COLUMN IF NOT EXISTS payload_inline BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS payload_bytes INTEGER;

-- Also add new method values for IG + rollout (SPEC 16)
ALTER TABLE attributions DROP CONSTRAINT IF EXISTS attributions_method_check;
ALTER TABLE attributions ADD CONSTRAINT attributions_method_check
    CHECK (method IN (
        'attention',
        'perturbation',
        'attention_fallback',
        'integrated_gradients',
        'attention_rollout'
    ));

-- Partial index: only offloaded spans need fast lookup by payload state
CREATE INDEX IF NOT EXISTS idx_spans_offloaded
    ON spans (started_at DESC)
    WHERE payload_inline = FALSE;

-- Admin visibility
COMMENT ON COLUMN spans.payload_url IS 'R2 object key for offloaded payload (NULL when inline)';
COMMENT ON COLUMN spans.payload_inline IS 'TRUE if input_data/output_data hold the payload; FALSE if payload is in R2';
COMMENT ON COLUMN spans.payload_bytes IS 'Uncompressed payload size in bytes (for metrics)';
