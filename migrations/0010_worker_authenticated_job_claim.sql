-- First worker mutation capability: claim only a Gazette reconstruction Job
-- using the authenticated PostgreSQL LOGIN mapped in runtime_principals.
-- The worker cannot choose tenant, project, worker identity, or operation.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_worker_function_owner') THEN
        CREATE ROLE foundry_worker_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

ALTER ROLE foundry_worker_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
    NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;

GRANT USAGE ON SCHEMA public, foundry_security TO foundry_worker_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_worker_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_worker_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_worker_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_worker_id() TO foundry_worker_function_owner;

GRANT SELECT, UPDATE ON public.foundry_jobs TO foundry_worker_function_owner;
GRANT INSERT ON public.foundry_job_events TO foundry_worker_function_owner;

DROP POLICY IF EXISTS foundry_jobs_worker_function_select ON public.foundry_jobs;
CREATE POLICY foundry_jobs_worker_function_select ON public.foundry_jobs
    FOR SELECT TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND (
            (status = 'queued' AND worker_id IS NULL)
            OR worker_id = foundry_security.current_worker_id()
        )
    );

DROP POLICY IF EXISTS foundry_jobs_worker_function_update ON public.foundry_jobs;
CREATE POLICY foundry_jobs_worker_function_update ON public.foundry_jobs
    FOR UPDATE TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND status = 'queued' AND worker_id IS NULL
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND operation = 'gazette.route.reconstruct'
        AND status = 'running'
        AND worker_id = foundry_security.current_worker_id()
    );

DROP POLICY IF EXISTS foundry_job_events_worker_function_insert ON public.foundry_job_events;
CREATE POLICY foundry_job_events_worker_function_insert ON public.foundry_job_events
    FOR INSERT TO foundry_worker_function_owner
    WITH CHECK (
        worker_id = foundry_security.current_worker_id()
        AND EXISTS (
            SELECT 1 FROM public.foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
              AND job.tenant_id = foundry_security.current_tenant_id()
              AND job.project_id = foundry_security.current_project_id()
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'running'
              AND job.worker_id = foundry_security.current_worker_id()
        )
    );

CREATE OR REPLACE FUNCTION public.foundry_claim_gazette_job(p_lease_seconds integer DEFAULT 60)
RETURNS SETOF public.foundry_jobs
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, foundry_security
AS $function$
DECLARE
    claimed public.foundry_jobs%ROWTYPE;
BEGIN
    IF p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION 'Lease must be between 5 and 3600 seconds'
            USING ERRCODE = '22023';
    END IF;
    IF foundry_security.current_principal_type() <> 'worker'
       OR foundry_security.current_worker_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required'
            USING ERRCODE = '42501';
    END IF;

    WITH candidate AS (
        SELECT job_id
        FROM public.foundry_jobs
        WHERE status = 'queued'
          AND worker_id IS NULL
          AND tenant_id = foundry_security.current_tenant_id()
          AND project_id = foundry_security.current_project_id()
          AND operation = 'gazette.route.reconstruct'
        ORDER BY created_at, job_id
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    UPDATE public.foundry_jobs AS job
    SET status = 'running',
        worker_id = foundry_security.current_worker_id(),
        lease_expires_at = clock_timestamp() + (p_lease_seconds * interval '1 second'),
        heartbeat_at = clock_timestamp(),
        started_at = COALESCE(job.started_at, clock_timestamp()),
        updated_at = clock_timestamp()
    FROM candidate
    WHERE job.job_id = candidate.job_id
      AND job.status = 'queued'
      AND job.worker_id IS NULL
    RETURNING job.* INTO claimed;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    INSERT INTO public.foundry_job_events(job_id, event_type, worker_id, detail)
    VALUES (
        claimed.job_id, 'job_claimed', foundry_security.current_worker_id(),
        jsonb_build_object('lease_seconds', p_lease_seconds)
    );
    RETURN NEXT claimed;
END
$function$;

GRANT CREATE ON SCHEMA public TO foundry_worker_function_owner;
ALTER FUNCTION public.foundry_claim_gazette_job(integer)
    OWNER TO foundry_worker_function_owner;
REVOKE CREATE ON SCHEMA public FROM foundry_worker_function_owner;
REVOKE ALL ON FUNCTION public.foundry_claim_gazette_job(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.foundry_claim_gazette_job(integer) TO foundry_runtime;
