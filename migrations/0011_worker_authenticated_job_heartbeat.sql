-- Extend the database-authenticated worker capability to lease heartbeats.
-- Identity and tenant scope continue to come only from session_user mapping.
DROP POLICY IF EXISTS foundry_jobs_worker_function_update ON foundry_jobs;
CREATE POLICY foundry_jobs_worker_function_update ON foundry_jobs
    FOR UPDATE TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND (
            (status = 'queued' AND worker_id IS NULL)
            OR (
                status = 'running'
                AND worker_id = foundry_security.current_worker_id()
                AND lease_expires_at > clock_timestamp()
            )
        )
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND status = 'running'
        AND worker_id = foundry_security.current_worker_id()
        AND lease_expires_at > clock_timestamp()
    );

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_worker_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_heartbeat_gazette_job(
            p_job_id text, p_lease_seconds integer DEFAULT 60
        )
        RETURNS SETOF foundry_jobs
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    updated foundry_jobs%%ROWTYPE;
BEGIN
    IF p_job_id IS NULL OR btrim(p_job_id) = ''
       OR p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION 'Job ID and lease between 5 and 3600 seconds are required'
            USING ERRCODE = '22023';
    END IF;
    IF foundry_security.current_principal_type() <> 'worker'
       OR foundry_security.current_worker_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required'
            USING ERRCODE = '42501';
    END IF;

    UPDATE foundry_jobs AS job
    SET heartbeat_at = clock_timestamp(),
        lease_expires_at = clock_timestamp() + (p_lease_seconds * interval '1 second'),
        updated_at = clock_timestamp()
    WHERE job.job_id = p_job_id
      AND job.tenant_id = foundry_security.current_tenant_id()
      AND job.project_id = foundry_security.current_project_id()
      AND job.operation = 'gazette.route.reconstruct'
      AND job.status = 'running'
      AND job.worker_id = foundry_security.current_worker_id()
      AND job.lease_expires_at > clock_timestamp()
    RETURNING job.* INTO updated;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Job lease is absent, expired, or owned by another worker'
            USING ERRCODE = '55000';
    END IF;

    INSERT INTO foundry_job_events(job_id, event_type, worker_id, detail)
    VALUES (
        updated.job_id, 'job_heartbeat', foundry_security.current_worker_id(),
        jsonb_build_object('lease_seconds', p_lease_seconds)
    );
    RETURN NEXT updated;
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT CREATE ON SCHEMA %I TO foundry_worker_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_heartbeat_gazette_job(text, integer) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_worker_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_heartbeat_gazette_job(text, integer) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_heartbeat_gazette_job(text, integer) TO foundry_runtime', target_schema);
END
$migration$;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_worker_function_owner FROM postgres;

