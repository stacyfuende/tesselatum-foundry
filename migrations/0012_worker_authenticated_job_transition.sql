-- Database-authenticated worker Job transition capability.
-- Only a live claim owned by session_user's mapped worker can advance the Job.
DROP POLICY IF EXISTS foundry_jobs_worker_function_select ON foundry_jobs;
CREATE POLICY foundry_jobs_worker_function_select ON foundry_jobs
    FOR SELECT TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND (
            (status = 'queued' AND worker_id IS NULL)
            OR worker_id = foundry_security.current_worker_id()
            OR (
                status IN ('waiting_for_review','succeeded','failed','cancelled')
                AND worker_id IS NULL
            )
        )
    );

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
            OR (status = 'running'
                AND worker_id = foundry_security.current_worker_id()
                AND lease_expires_at > clock_timestamp())
        )
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND (
            (status = 'running' AND worker_id = foundry_security.current_worker_id()
             AND lease_expires_at > clock_timestamp())
            OR (status IN ('queued','waiting_for_review','succeeded','failed','cancelled')
                AND worker_id IS NULL AND lease_expires_at IS NULL)
        )
    );

DROP POLICY IF EXISTS foundry_job_events_worker_function_insert ON foundry_job_events;
CREATE POLICY foundry_job_events_worker_function_insert ON foundry_job_events
    FOR INSERT TO foundry_worker_function_owner
    WITH CHECK (
        worker_id = foundry_security.current_worker_id()
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
              AND job.tenant_id = foundry_security.current_tenant_id()
              AND job.project_id = foundry_security.current_project_id()
              AND job.operation = 'gazette.route.reconstruct'
        )
    );

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_worker_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_transition_gazette_job(
            p_job_id text,
            p_new_status text,
            p_event_type text,
            p_stage text DEFAULT NULL,
            p_checkpoint jsonb DEFAULT NULL,
            p_run_ids jsonb DEFAULT NULL,
            p_artifact_refs jsonb DEFAULT NULL,
            p_error jsonb DEFAULT NULL,
            p_detail jsonb DEFAULT '{}'::jsonb
        )
        RETURNS SETOF foundry_jobs
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    updated foundry_jobs%%ROWTYPE;
    actor_worker text := foundry_security.current_worker_id();
    release_lease boolean;
    terminal boolean;
BEGIN
    IF p_job_id IS NULL OR btrim(p_job_id) = ''
       OR p_new_status IS NULL
       OR p_event_type IS NULL OR btrim(p_event_type) = ''
       OR p_new_status NOT IN ('running','queued','waiting_for_review','succeeded','failed','cancelled') THEN
        RAISE EXCEPTION 'Job, event type and supported target status are required'
            USING ERRCODE = '22023';
    END IF;
    IF foundry_security.current_principal_type() <> 'worker' OR actor_worker IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required'
            USING ERRCODE = '42501';
    END IF;

    release_lease := p_new_status IN ('queued','waiting_for_review','succeeded','failed','cancelled');
    terminal := p_new_status IN ('succeeded','failed','cancelled');

    UPDATE foundry_jobs AS job
    SET status = p_new_status,
        stage = COALESCE(p_stage, job.stage),
        checkpoint = COALESCE(p_checkpoint, job.checkpoint),
        run_ids = COALESCE(p_run_ids, job.run_ids),
        artifact_refs = COALESCE(p_artifact_refs, job.artifact_refs),
        error = p_error,
        worker_id = CASE WHEN release_lease THEN NULL ELSE actor_worker END,
        lease_expires_at = CASE WHEN release_lease THEN NULL ELSE job.lease_expires_at END,
        heartbeat_at = CASE WHEN release_lease THEN NULL ELSE job.heartbeat_at END,
        finished_at = CASE WHEN terminal THEN clock_timestamp() ELSE NULL END,
        updated_at = clock_timestamp()
    WHERE job.job_id = p_job_id
      AND job.tenant_id = foundry_security.current_tenant_id()
      AND job.project_id = foundry_security.current_project_id()
      AND job.operation = 'gazette.route.reconstruct'
      AND job.status = 'running'
      AND job.worker_id = actor_worker
      AND job.lease_expires_at > clock_timestamp()
      AND p_new_status IN ('running','queued','waiting_for_review','succeeded','failed','cancelled')
    RETURNING job.* INTO updated;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'No live Gazette Job claim is owned by this worker'
            USING ERRCODE = '55000';
    END IF;

    INSERT INTO foundry_job_events(job_id,event_type,stage,worker_id,detail)
    VALUES (updated.job_id,p_event_type,p_stage,actor_worker,COALESCE(p_detail,'{}'::jsonb));
    RETURN NEXT updated;
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT CREATE ON SCHEMA %I TO foundry_worker_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_worker_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_transition_gazette_job(text,text,text,text,jsonb,jsonb,jsonb,jsonb,jsonb) TO foundry_runtime', target_schema);
END
$migration$;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_worker_function_owner FROM postgres;

