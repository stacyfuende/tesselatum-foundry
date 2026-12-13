-- Tenant-scoped durable Run and Validation Report persistence.
-- Apply only through an explicitly approved migration process.
BEGIN;

CREATE TABLE IF NOT EXISTS foundry_runs (
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    run_id text NOT NULL,
    status text NOT NULL CHECK (
        status IN (
            'queued', 'waiting_for_resources', 'running',
            'succeeded', 'failed', 'cancelled', 'timed_out'
        )
    ),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    creation_sequence bigint NOT NULL CHECK (creation_sequence > 0),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (tenant_id, project_id, run_id),
    UNIQUE (tenant_id, project_id, creation_sequence),
    CHECK (payload->>'run_id' = run_id),
    CHECK (payload->>'status' = status)
);

CREATE INDEX IF NOT EXISTS foundry_runs_scope_created_idx
    ON foundry_runs (tenant_id, project_id, created_at, creation_sequence, run_id);
CREATE INDEX IF NOT EXISTS foundry_runs_scope_status_idx
    ON foundry_runs (tenant_id, project_id, status, updated_at);

CREATE TABLE IF NOT EXISTS foundry_run_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    run_id text NOT NULL,
    event_sequence bigint NOT NULL CHECK (event_sequence > 0),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event_type text NOT NULL CHECK (length(btrim(event_type)) > 0),
    detail jsonb,
    UNIQUE (tenant_id, project_id, run_id, event_sequence),
    FOREIGN KEY (tenant_id, project_id, run_id)
        REFERENCES foundry_runs (tenant_id, project_id, run_id)
        ON DELETE RESTRICT,
    CHECK (detail IS NULL OR jsonb_typeof(detail) = 'object')
);

CREATE INDEX IF NOT EXISTS foundry_run_events_scope_run_idx
    ON foundry_run_events (tenant_id, project_id, run_id, event_sequence);

CREATE TABLE IF NOT EXISTS foundry_validation_reports (
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    report_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    checksum_sha256 char(64) NOT NULL CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (tenant_id, project_id, report_id),
    CHECK (payload->>'report_id' = report_id)
);

CREATE INDEX IF NOT EXISTS foundry_validation_reports_scope_created_idx
    ON foundry_validation_reports (tenant_id, project_id, created_at, report_id);

-- All three tables use the same transaction-local scope convention as the
-- tenant Artifact catalog. SQL predicates in the repository remain mandatory.
ALTER TABLE foundry_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_runs_tenant_project_scope ON foundry_runs;
CREATE POLICY foundry_runs_tenant_project_scope ON foundry_runs
    USING (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    )
    WITH CHECK (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    );

ALTER TABLE foundry_run_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_run_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_run_events_tenant_project_scope ON foundry_run_events;
CREATE POLICY foundry_run_events_tenant_project_scope ON foundry_run_events
    USING (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    )
    WITH CHECK (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    );

ALTER TABLE foundry_validation_reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_validation_reports FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_validation_reports_tenant_project_scope ON foundry_validation_reports;
CREATE POLICY foundry_validation_reports_tenant_project_scope ON foundry_validation_reports
    USING (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    )
    WITH CHECK (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    );

CREATE OR REPLACE FUNCTION foundry_reject_run_event_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'Foundry Run events are append-only'
        USING ERRCODE = '55000';
END;
$$;

DROP TRIGGER IF EXISTS foundry_run_events_immutable ON foundry_run_events;
CREATE TRIGGER foundry_run_events_immutable
    BEFORE UPDATE OR DELETE ON foundry_run_events
    FOR EACH ROW EXECUTE FUNCTION foundry_reject_run_event_mutation();

DROP TRIGGER IF EXISTS foundry_run_events_no_truncate ON foundry_run_events;
CREATE TRIGGER foundry_run_events_no_truncate
    BEFORE TRUNCATE ON foundry_run_events
    FOR EACH STATEMENT EXECUTE FUNCTION foundry_reject_run_event_mutation();

COMMIT;
