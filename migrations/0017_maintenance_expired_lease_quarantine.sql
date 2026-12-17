-- Maintenance is a separate, narrowly scoped capability. It never executes
-- workflow stages or requeues Jobs. Expired active effects are quarantined and
-- their parent Jobs are failed for explicit human reconciliation.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_maintenance_function_owner') THEN
        CREATE ROLE foundry_maintenance_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_maintenance_runtime') THEN
        CREATE ROLE foundry_maintenance_runtime NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

ALTER TABLE foundry_security.runtime_principals
    DROP CONSTRAINT IF EXISTS runtime_principals_type_worker_check,
    ADD CONSTRAINT runtime_principals_type_worker_check CHECK (
        (principal_type = 'application' AND worker_id IS NULL)
        OR (principal_type = 'worker' AND worker_id IS NOT NULL AND btrim(worker_id) <> '')
        OR (principal_type = 'maintenance' AND worker_id IS NULL)
    );

GRANT USAGE ON SCHEMA foundry_security TO foundry_maintenance_function_owner;
GRANT foundry_security_owner TO postgres;
SET ROLE foundry_security_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_maintenance_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_maintenance_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_maintenance_function_owner;
RESET ROLE;
REVOKE foundry_security_owner FROM postgres;
GRANT SELECT, UPDATE ON foundry_jobs TO foundry_maintenance_function_owner;
GRANT SELECT, UPDATE ON foundry_stage_effects TO foundry_maintenance_function_owner;
GRANT INSERT ON foundry_job_events TO foundry_maintenance_function_owner;
GRANT USAGE, SELECT ON SEQUENCE foundry_job_events_event_id_seq TO foundry_maintenance_function_owner;

DROP POLICY IF EXISTS foundry_jobs_maintenance_function_select ON foundry_jobs;
CREATE POLICY foundry_jobs_maintenance_function_select ON foundry_jobs
    FOR SELECT TO foundry_maintenance_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation = 'gazette.route.reconstruct'
    );

DROP POLICY IF EXISTS foundry_jobs_maintenance_function_update ON foundry_jobs;
CREATE POLICY foundry_jobs_maintenance_function_update ON foundry_jobs
    FOR UPDATE TO foundry_maintenance_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation = 'gazette.route.reconstruct'
        AND status = 'running'
        AND lease_expires_at <= clock_timestamp()
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation = 'gazette.route.reconstruct'
        AND status = 'failed'
        AND worker_id IS NULL
        AND lease_expires_at IS NULL
    );

DROP POLICY IF EXISTS foundry_stage_effects_maintenance_function_select ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_maintenance_function_select ON foundry_stage_effects
    FOR SELECT TO foundry_maintenance_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
    );

DROP POLICY IF EXISTS foundry_stage_effects_maintenance_function_update ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_maintenance_function_update ON foundry_stage_effects
    FOR UPDATE TO foundry_maintenance_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND status = 'in_progress'
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'maintenance'
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND status = 'reconciliation_required'
        AND execution_token IS NULL
        AND lease_expires_at IS NULL
    );

DROP POLICY IF EXISTS foundry_job_events_maintenance_function_insert ON foundry_job_events;
CREATE POLICY foundry_job_events_maintenance_function_insert ON foundry_job_events
    FOR INSERT TO foundry_maintenance_function_owner
    WITH CHECK (
        worker_id IS NULL
        AND event_type = 'job_lease_expired_quarantined'
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
              AND job.tenant_id = foundry_security.current_tenant_id()
              AND job.project_id = foundry_security.current_project_id()
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'failed'
        )
    );

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_maintenance_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_maintenance_function_owner', target_schema);
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_quarantine_expired_gazette_jobs(
            p_batch_size integer DEFAULT 25
        )
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    candidate foundry_jobs%%ROWTYPE;
    affected_effects integer;
    recovered_ids jsonb := '[]'::jsonb;
    recovered_count integer := 0;
    effect_count integer := 0;
BEGIN
    IF foundry_security.current_principal_type() <> 'maintenance'
       OR foundry_security.current_tenant_id() IS NULL
       OR foundry_security.current_project_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated maintenance principal required'
            USING ERRCODE = '42501';
    END IF;
    IF p_batch_size IS NULL OR p_batch_size < 1 OR p_batch_size > 100 THEN
        RAISE EXCEPTION 'Maintenance batch size must be between 1 and 100'
            USING ERRCODE = '22023';
    END IF;

    FOR candidate IN
        SELECT job.*
        FROM foundry_jobs AS job
        WHERE job.tenant_id = foundry_security.current_tenant_id()
          AND job.project_id = foundry_security.current_project_id()
          AND job.operation = 'gazette.route.reconstruct'
          AND job.status = 'running'
          AND job.worker_id IS NOT NULL
          AND job.lease_expires_at <= clock_timestamp()
        ORDER BY job.lease_expires_at, job.job_id
        LIMIT p_batch_size
        FOR UPDATE SKIP LOCKED
    LOOP
        UPDATE foundry_stage_effects AS effect
        SET status = 'reconciliation_required',
            execution_token = NULL,
            lease_expires_at = NULL,
            reconciliation_reason = 'parent_job_lease_expired; human reconciliation required',
            updated_at = clock_timestamp()
        WHERE effect.job_id = candidate.job_id
          AND effect.tenant_id = candidate.tenant_id
          AND effect.project_id = candidate.project_id
          AND effect.operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
          AND effect.status = 'in_progress';
        GET DIAGNOSTICS affected_effects = ROW_COUNT;
        effect_count := effect_count + affected_effects;

        UPDATE foundry_jobs AS job
        SET status = 'failed',
            worker_id = NULL,
            lease_expires_at = NULL,
            heartbeat_at = NULL,
            finished_at = clock_timestamp(),
            updated_at = clock_timestamp(),
            error = jsonb_build_object(
                'code', 'expired_worker_lease',
                'message', 'Worker lease expired; Job quarantined for operator review.',
                'quarantined_stage_effects', affected_effects
            )
        WHERE job.job_id = candidate.job_id
          AND job.tenant_id = candidate.tenant_id
          AND job.project_id = candidate.project_id
          AND job.status = 'running'
          AND job.lease_expires_at <= clock_timestamp();

        IF FOUND THEN
            INSERT INTO foundry_job_events(job_id, event_type, detail)
            VALUES (
                candidate.job_id,
                'job_lease_expired_quarantined',
                jsonb_build_object(
                    'previous_worker_id', candidate.worker_id,
                    'quarantined_stage_effects', affected_effects,
                    'policy', 'no_automatic_replay',
                    'maintenance_login', session_user
                )
            );
            recovered_count := recovered_count + 1;
            recovered_ids := recovered_ids || jsonb_build_array(candidate.job_id);
        END IF;
    END LOOP;

    RETURN jsonb_build_object(
        'recovered_count', recovered_count,
        'quarantined_effect_count', effect_count,
        'job_ids', recovered_ids
    );
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_quarantine_expired_gazette_jobs(integer) OWNER TO foundry_maintenance_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_maintenance_function_owner', target_schema);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO foundry_maintenance_runtime', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_quarantine_expired_gazette_jobs(integer) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_quarantine_expired_gazette_jobs(integer) TO foundry_maintenance_runtime', target_schema);
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_maintenance_function_owner;
DO $acl$
DECLARE
    target_schema name := current_schema();
    existing_roles text;
BEGIN
    SELECT string_agg(format('%I', rolname), ', ' ORDER BY rolname)
    INTO existing_roles
    FROM pg_roles
    WHERE rolname = ANY (ARRAY['anon', 'authenticated', 'service_role']);

    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_quarantine_expired_gazette_jobs(integer) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_maintenance_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_maintenance_function_owner','foundry_maintenance_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
