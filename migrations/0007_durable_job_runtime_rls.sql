-- Tenant isolation for durable orchestration records.
-- Runtime principals are mapped by the authenticated PostgreSQL login (session_user).
-- Caller-controlled GUCs are deliberately not used as an identity source.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_runtime') THEN
        CREATE ROLE foundry_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS foundry_security;
REVOKE ALL ON SCHEMA foundry_security FROM PUBLIC;
GRANT USAGE ON SCHEMA foundry_security TO foundry_runtime;

CREATE TABLE IF NOT EXISTS foundry_security.runtime_principals (
    login_role name PRIMARY KEY,
    tenant_id text NOT NULL CHECK (btrim(tenant_id) <> ''),
    project_id text NOT NULL CHECK (btrim(project_id) <> ''),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON foundry_security.runtime_principals FROM PUBLIC, foundry_runtime;

CREATE OR REPLACE FUNCTION foundry_security.current_tenant_id()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, foundry_security
AS $function$
    SELECT tenant_id
    FROM foundry_security.runtime_principals
    WHERE login_role = session_user AND active
$function$;

CREATE OR REPLACE FUNCTION foundry_security.current_project_id()
RETURNS text
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, foundry_security
AS $function$
    SELECT project_id
    FROM foundry_security.runtime_principals
    WHERE login_role = session_user AND active
$function$;

REVOKE ALL ON FUNCTION foundry_security.current_tenant_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION foundry_security.current_project_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_runtime;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_runtime;

-- Fail closed for a login without an explicit protected principal mapping.
ALTER TABLE foundry_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_jobs_runtime_tenant_scope ON foundry_jobs;
CREATE POLICY foundry_jobs_runtime_tenant_scope ON foundry_jobs
    FOR SELECT TO foundry_runtime
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
    );

ALTER TABLE foundry_job_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_job_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_job_events_runtime_tenant_scope ON foundry_job_events;
CREATE POLICY foundry_job_events_runtime_tenant_scope ON foundry_job_events
    FOR SELECT TO foundry_runtime
    USING (
        EXISTS (
            SELECT 1
            FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
        )
    );

ALTER TABLE foundry_stage_effects ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_stage_effects FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_stage_effects_runtime_tenant_scope ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_runtime_tenant_scope ON foundry_stage_effects
    FOR SELECT TO foundry_runtime
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
    );

-- Read-only grants are intentional at this stage. Mutations remain denied until
-- worker-authenticated, narrowly scoped database operations are installed.
GRANT SELECT ON foundry_jobs, foundry_job_events, foundry_stage_effects TO foundry_runtime;


-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
