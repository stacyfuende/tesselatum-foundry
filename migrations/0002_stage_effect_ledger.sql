-- Receiver-side idempotency for external workflow effects.
-- Expired in-progress effects are quarantined for reconciliation, never replayed blindly.
CREATE TABLE IF NOT EXISTS foundry_stage_effects (
 effect_id text PRIMARY KEY,
 tenant_id text NOT NULL, project_id text NOT NULL, operation text NOT NULL,
 stage text NOT NULL, idempotency_key text NOT NULL,
 request_checksum char(64) NOT NULL, request jsonb NOT NULL,
 status text NOT NULL CHECK (status IN ('in_progress','succeeded','reconciliation_required')),
 execution_token text, lease_expires_at timestamptz,
 attempt_count integer NOT NULL DEFAULT 1 CHECK (attempt_count > 0),
 result jsonb, reconciliation_reason text,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz,
 UNIQUE (tenant_id,project_id,operation,stage,idempotency_key),
 CHECK (
  (status='in_progress' AND execution_token IS NOT NULL AND lease_expires_at IS NOT NULL AND result IS NULL AND completed_at IS NULL)
  OR (status='succeeded' AND execution_token IS NULL AND lease_expires_at IS NULL AND result IS NOT NULL AND completed_at IS NOT NULL)
  OR (status='reconciliation_required' AND execution_token IS NULL AND lease_expires_at IS NULL AND completed_at IS NULL)
 )
);
CREATE INDEX IF NOT EXISTS foundry_stage_effects_in_progress_idx
 ON foundry_stage_effects(lease_expires_at) WHERE status='in_progress';
CREATE INDEX IF NOT EXISTS foundry_stage_effects_owner_idx
 ON foundry_stage_effects(tenant_id,project_id,created_at DESC);
