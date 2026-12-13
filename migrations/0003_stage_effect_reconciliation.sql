-- Persist the evidence and actor when an uncertain provider effect is reconciled.
ALTER TABLE foundry_stage_effects
    ADD COLUMN IF NOT EXISTS reconciliation_evidence jsonb,
    ADD COLUMN IF NOT EXISTS resolved_by text,
    ADD COLUMN IF NOT EXISTS resolved_at timestamptz;
