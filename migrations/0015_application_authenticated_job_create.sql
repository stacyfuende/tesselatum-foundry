-- Application Job creation is a database capability, not direct table DML.
-- Scope is derived from the protected session_user principal mapping.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_application_function_owner') THEN
        CREATE ROLE foundry_application_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;


GRANT USAGE, CREATE ON SCHEMA foundry_security TO foundry_application_function_owner;
GRANT USAGE ON SCHEMA foundry_security TO foundry_application_function_owner;
GRANT foundry_security_owner TO postgres;
SET ROLE foundry_security_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_application_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_application_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_application_function_owner;
RESET ROLE;
REVOKE foundry_security_owner FROM postgres;

GRANT SELECT, INSERT ON foundry_jobs TO foundry_application_function_owner;
GRANT SELECT, INSERT ON foundry_job_events TO foundry_application_function_owner;
GRANT USAGE, SELECT ON SEQUENCE foundry_job_events_event_id_seq TO foundry_application_function_owner;

DROP POLICY IF EXISTS foundry_jobs_application_function_select ON foundry_jobs;
CREATE POLICY foundry_jobs_application_function_select ON foundry_jobs
    FOR SELECT TO foundry_application_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'application'
    );

DROP POLICY IF EXISTS foundry_jobs_application_function_insert ON foundry_jobs;
CREATE POLICY foundry_jobs_application_function_insert ON foundry_jobs
    FOR INSERT TO foundry_application_function_owner
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'application'
        AND status = 'queued'
        AND worker_id IS NULL
        AND lease_expires_at IS NULL
    );

DROP POLICY IF EXISTS foundry_job_events_application_function_insert ON foundry_job_events;
CREATE POLICY foundry_job_events_application_function_insert ON foundry_job_events
    FOR INSERT TO foundry_application_function_owner
    WITH CHECK (
        worker_id IS NULL
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
              AND job.tenant_id = foundry_security.current_tenant_id()
              AND job.project_id = foundry_security.current_project_id()
        )
    );

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_application_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_create_application_job(
            p_tenant_id text,
            p_project_id text,
            p_operation text,
            p_idempotency_key text,
            p_request_checksum text,
            p_request jsonb
        )
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    created_job foundry_jobs%%ROWTYPE;
    existing_job foundry_jobs%%ROWTYPE;
    was_created boolean := false;
BEGIN
    IF foundry_security.current_principal_type() <> 'application'
       OR foundry_security.current_tenant_id() IS NULL
       OR foundry_security.current_project_id() IS NULL
       OR p_tenant_id IS DISTINCT FROM foundry_security.current_tenant_id()
       OR p_project_id IS DISTINCT FROM foundry_security.current_project_id() THEN
        RAISE EXCEPTION 'Authenticated application principal required'
            USING ERRCODE = '42501';
    END IF;
    IF p_operation IS NULL OR btrim(p_operation) = ''
       OR p_idempotency_key IS NULL OR btrim(p_idempotency_key) = ''
       OR length(p_idempotency_key) > 255
       OR p_request_checksum IS NULL OR p_request_checksum !~ '^[0-9a-f]{64}$'
       OR p_request IS NULL OR jsonb_typeof(p_request) <> 'object' THEN
        RAISE EXCEPTION 'Valid operation, idempotency key, checksum and object request are required'
            USING ERRCODE = '22023';
    END IF;

    INSERT INTO foundry_jobs (
        job_id, tenant_id, project_id, operation, status,
        idempotency_key, request_checksum, request
    )
    VALUES (
        'job:' || gen_random_uuid()::text,
        foundry_security.current_tenant_id(),
        foundry_security.current_project_id(),
        p_operation, 'queued', p_idempotency_key, p_request_checksum, p_request
    )
    ON CONFLICT (tenant_id, project_id, operation, idempotency_key)
    DO NOTHING
    RETURNING * INTO created_job;

    IF FOUND THEN
        was_created := true;
        INSERT INTO foundry_job_events(job_id, event_type, detail)
        VALUES (
            created_job.job_id, 'job_queued',
            jsonb_build_object('operation', p_operation)
        );
        existing_job := created_job;
    ELSE
        SELECT * INTO existing_job
        FROM foundry_jobs
        WHERE tenant_id = foundry_security.current_tenant_id()
          AND project_id = foundry_security.current_project_id()
          AND operation = p_operation
          AND idempotency_key = p_idempotency_key
        ;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Idempotent Job could not be resolved'
                USING ERRCODE = '55000';
        END IF;
        IF existing_job.request_checksum <> p_request_checksum THEN
            RAISE EXCEPTION 'Idempotency key was already used with a different request'
                USING ERRCODE = '23505';
        END IF;
    END IF;

    RETURN jsonb_build_object('job', to_jsonb(existing_job), 'created', was_created);
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_application_function_owner', target_schema);
    EXECUTE format(
        'ALTER FUNCTION %I.foundry_create_application_job(text,text,text,text,text,jsonb) OWNER TO foundry_application_function_owner',
        target_schema
    );
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_application_function_owner', target_schema);
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_create_application_job(text,text,text,text,text,jsonb) FROM PUBLIC',
        target_schema
    );
    EXECUTE format(
        'GRANT EXECUTE ON FUNCTION %I.foundry_create_application_job(text,text,text,text,text,jsonb) TO foundry_runtime',
        target_schema
    );
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_application_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_create_application_job(text,text,text,text,text,jsonb) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_application_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_application_function_owner') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
