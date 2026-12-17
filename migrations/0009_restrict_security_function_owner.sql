-- Remove superuser ownership from SECURITY DEFINER identity helpers.
-- The owner can read only the protected principal map and has no login,
-- bypass-RLS, table ownership, or general runtime mutation privileges.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_security_owner') THEN
        CREATE ROLE foundry_security_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;


GRANT USAGE, CREATE ON SCHEMA foundry_security TO foundry_security_owner;
GRANT SELECT ON foundry_security.runtime_principals TO foundry_security_owner;

-- Supabase's migration connection is postgres but is not a superuser. Grant
-- it temporary SET ROLE membership solely for the ownership transfer.
GRANT foundry_security_owner TO postgres;

ALTER FUNCTION foundry_security.current_tenant_id() OWNER TO foundry_security_owner;
ALTER FUNCTION foundry_security.current_project_id() OWNER TO foundry_security_owner;
ALTER FUNCTION foundry_security.current_principal_type() OWNER TO foundry_security_owner;
ALTER FUNCTION foundry_security.current_worker_id() OWNER TO foundry_security_owner;

REVOKE ALL ON FUNCTION foundry_security.current_tenant_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION foundry_security.current_project_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION foundry_security.current_principal_type() FROM PUBLIC;
REVOKE ALL ON FUNCTION foundry_security.current_worker_id() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_runtime;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_runtime;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_runtime;
GRANT EXECUTE ON FUNCTION foundry_security.current_worker_id() TO foundry_runtime;

-- Drop the migration connection's temporary membership after all owner-only
-- privilege changes are complete.
REVOKE foundry_security_owner FROM postgres;


-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_security_owner') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
