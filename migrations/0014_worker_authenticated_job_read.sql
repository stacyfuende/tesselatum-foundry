-- Worker Job lookup is bound to the authenticated PostgreSQL login.
-- The caller supplies only a Job identifier; tenant, project and worker identity
-- are derived from session_user through the protected principal mapping.
-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_worker_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_get_claimed_gazette_job(p_job_id text)
        RETURNS SETOF foundry_jobs
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
BEGIN
    IF p_job_id IS NULL OR btrim(p_job_id) = '' THEN
        RAISE EXCEPTION 'Job ID is required' USING ERRCODE = '22023';
    END IF;
    IF foundry_security.current_principal_type() IS DISTINCT FROM 'worker'
       OR foundry_security.current_worker_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required'
            USING ERRCODE = '42501';
    END IF;
    RETURN QUERY
    SELECT job.*
    FROM foundry_jobs AS job
    WHERE job.job_id = p_job_id
      AND job.tenant_id = foundry_security.current_tenant_id()
      AND job.project_id = foundry_security.current_project_id()
      AND job.operation = 'gazette.route.reconstruct'
      AND job.status = 'running'
      AND job.worker_id = foundry_security.current_worker_id()
      AND job.lease_expires_at > clock_timestamp();
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT CREATE ON SCHEMA %I TO foundry_worker_function_owner', target_schema);
    EXECUTE format(
        'ALTER FUNCTION %I.foundry_get_claimed_gazette_job(text) OWNER TO foundry_worker_function_owner',
        target_schema
    );
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_worker_function_owner', target_schema);
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_get_claimed_gazette_job(text) FROM PUBLIC',
        target_schema
    );
    EXECUTE format(
        'GRANT EXECUTE ON FUNCTION %I.foundry_get_claimed_gazette_job(text) TO foundry_runtime',
        target_schema
    );
END
$migration$;

-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_worker_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_get_claimed_gazette_job(text) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_worker_function_owner FROM postgres;

