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

ALTER ROLE foundry_security_owner NOLOGIN NOSUPERUSER NOCREATEDB
    NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;

GRANT USAGE, CREATE ON SCHEMA foundry_security TO foundry_security_owner;
GRANT SELECT ON foundry_security.runtime_principals TO foundry_security_owner;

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
