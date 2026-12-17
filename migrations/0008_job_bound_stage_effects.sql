-- Bind every external stage effect to the exact durable Job and worker identity.
-- Existing unbound effects are not guessed or backfilled: stop and reconcile them first.
ALTER TABLE foundry_jobs
    ADD CONSTRAINT foundry_jobs_job_tenant_project_uniq
    UNIQUE (job_id, tenant_id, project_id);

ALTER TABLE foundry_stage_effects
    ADD COLUMN job_id text,
    ADD COLUMN IF NOT EXISTS worker_id text;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM foundry_stage_effects) THEN
        RAISE EXCEPTION
            'Stage-effect rows require explicit job_id and worker_id reconciliation before migration 0008';
    END IF;
END
$$;

ALTER TABLE foundry_stage_effects
    ALTER COLUMN job_id SET NOT NULL,
    ALTER COLUMN worker_id SET NOT NULL,
    ADD CONSTRAINT foundry_stage_effects_job_scope_fk
        FOREIGN KEY (job_id, tenant_id, project_id)
        REFERENCES foundry_jobs (job_id, tenant_id, project_id)
        ON DELETE RESTRICT;

CREATE INDEX IF NOT EXISTS foundry_stage_effects_job_worker_idx
    ON foundry_stage_effects(job_id, worker_id, created_at DESC);

-- A worker may read queued jobs in its own tenant/project and jobs it owns.
-- It cannot read another worker's claimed jobs or effects.
ALTER TABLE foundry_security.runtime_principals
    ADD COLUMN IF NOT EXISTS worker_id text,
    ADD COLUMN IF NOT EXISTS principal_type text NOT NULL DEFAULT 'application';

ALTER TABLE foundry_security.runtime_principals
    DROP CONSTRAINT IF EXISTS runtime_principals_type_worker_check,
    ADD CONSTRAINT runtime_principals_type_worker_check
        CHECK (
            (principal_type = 'application' AND worker_id IS NULL)
            OR (principal_type = 'worker' AND worker_id IS NOT NULL AND btrim(worker_id) <> '')
        );

CREATE UNIQUE INDEX IF NOT EXISTS runtime_principals_active_worker_id_uniq
    ON foundry_security.runtime_principals(worker_id)
    WHERE active AND principal_type = 'worker';

CREATE OR REPLACE FUNCTION foundry_security.current_principal_type()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, foundry_security
AS $function$
    SELECT principal_type
    FROM foundry_security.runtime_principals
    WHERE login_role = session_user AND active
$function$;

REVOKE ALL ON FUNCTION foundry_security.current_principal_type() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_runtime;

CREATE OR REPLACE FUNCTION foundry_security.current_worker_id()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, foundry_security
AS $function$
    SELECT worker_id
    FROM foundry_security.runtime_principals
    WHERE login_role = session_user AND active AND principal_type = 'worker'
$function$;

REVOKE ALL ON FUNCTION foundry_security.current_worker_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION foundry_security.current_worker_id() TO foundry_runtime;

DROP POLICY IF EXISTS foundry_jobs_runtime_tenant_scope ON foundry_jobs;
CREATE POLICY foundry_jobs_runtime_tenant_scope ON foundry_jobs
    FOR SELECT TO foundry_runtime
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND (
            foundry_security.current_principal_type() = 'application'
            OR (
                foundry_security.current_principal_type() = 'worker'
                AND operation = 'gazette.route.reconstruct'
                AND (
                    (status = 'queued' AND worker_id IS NULL)
                    OR worker_id = foundry_security.current_worker_id()
                )
            )
        )
    );

DROP POLICY IF EXISTS foundry_job_events_runtime_tenant_scope ON foundry_job_events;
CREATE POLICY foundry_job_events_runtime_tenant_scope ON foundry_job_events
    FOR SELECT TO foundry_runtime
    USING (
        EXISTS (
            SELECT 1
            FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
        )
        AND (
            foundry_security.current_principal_type() = 'application'
            OR (
                foundry_security.current_principal_type() = 'worker'
                AND (
                    foundry_job_events.worker_id IS NULL
                    OR foundry_job_events.worker_id = foundry_security.current_worker_id()
                )
            )
        )
    );

DROP POLICY IF EXISTS foundry_stage_effects_runtime_tenant_scope ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_runtime_tenant_scope ON foundry_stage_effects
    FOR SELECT TO foundry_runtime
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND (
            foundry_security.current_principal_type() = 'application'
            OR (
                foundry_security.current_principal_type() = 'worker'
                AND operation = 'gazette.route.reconstruct'
                AND worker_id = foundry_security.current_worker_id()
            )
        )
    );
