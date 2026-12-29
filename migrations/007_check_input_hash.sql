-- Migration 007: notice when a trace is sent again with different content
-- The hash covers what the judge reads. A new hash makes the stored verdict stale.

ALTER TABLE hallucination_checks
    ADD COLUMN IF NOT EXISTS input_hash TEXT;
