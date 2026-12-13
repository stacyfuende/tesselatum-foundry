-- Foundry durable orchestration Jobs. Apply only through the migration runner.
CREATE TABLE IF NOT EXISTS foundry_jobs (
 job_id text PRIMARY KEY, tenant_id text NOT NULL, project_id text NOT NULL,
 operation text NOT NULL, status text NOT NULL CHECK (status IN
 ('queued','running','waiting_for_review','succeeded','failed','cancelled')),
 idempotency_key text NOT NULL, request_checksum char(64) NOT NULL,
 request jsonb NOT NULL, stage text, checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
 worker_id text, lease_expires_at timestamptz, heartbeat_at timestamptz,
 attempt integer NOT NULL DEFAULT 1 CHECK (attempt > 0),
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz, finished_at timestamptz, error jsonb,
 run_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
 artifact_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
 UNIQUE (tenant_id, project_id, operation, idempotency_key),
 CHECK ((status='running' AND worker_id IS NOT NULL AND lease_expires_at IS NOT NULL) OR status<>'running'),
 CHECK ((status IN ('succeeded','failed','cancelled') AND finished_at IS NOT NULL)
        OR status NOT IN ('succeeded','failed','cancelled'))
);
CREATE INDEX IF NOT EXISTS foundry_jobs_claim_idx ON foundry_jobs(created_at,job_id) WHERE status='queued';
CREATE INDEX IF NOT EXISTS foundry_jobs_expired_lease_idx ON foundry_jobs(lease_expires_at) WHERE status='running';
CREATE INDEX IF NOT EXISTS foundry_jobs_owner_idx ON foundry_jobs(tenant_id,project_id,created_at DESC);
CREATE TABLE IF NOT EXISTS foundry_job_events (
 event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 job_id text NOT NULL REFERENCES foundry_jobs(job_id) ON DELETE RESTRICT,
 occurred_at timestamptz NOT NULL DEFAULT now(), event_type text NOT NULL,
 stage text, worker_id text, detail jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS foundry_job_events_job_idx ON foundry_job_events(job_id,event_id);
-- Grant application roles SELECT/INSERT on events only; do not grant UPDATE or DELETE.


-- Event records are immutable even if an application role is accidentally granted
-- broader table privileges. Corrections are represented by new events.
CREATE OR REPLACE FUNCTION foundry_reject_job_event_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'foundry_job_events is append-only; % is prohibited', TG_OP
   USING ERRCODE = '55000';
END;
$$;
DROP TRIGGER IF EXISTS foundry_job_events_immutable ON foundry_job_events;
CREATE TRIGGER foundry_job_events_immutable
BEFORE UPDATE OR DELETE ON foundry_job_events
FOR EACH ROW EXECUTE FUNCTION foundry_reject_job_event_mutation();

DROP TRIGGER IF EXISTS foundry_job_events_no_truncate ON foundry_job_events;
CREATE TRIGGER foundry_job_events_no_truncate
BEFORE TRUNCATE ON foundry_job_events
FOR EACH STATEMENT EXECUTE FUNCTION foundry_reject_job_event_mutation();
