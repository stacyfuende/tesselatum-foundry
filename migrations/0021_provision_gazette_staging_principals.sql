-- Provision separate restricted LOGIN principals for the Gazette operator and worker.
-- Credentials are generated inside PostgreSQL and held only in a locked,
-- temporary handoff table until they are transferred to the Render secret store.
DO $provision$
DECLARE
    app_password text := encode(gen_random_bytes(32), 'hex');
    worker_password text := encode(gen_random_bytes(32), 'hex');
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname IN ('foundry_app_staging','foundry_worker_staging')) THEN
        RAISE EXCEPTION 'A staging Foundry login already exists; refusing to replace credentials';
    END IF;

    EXECUTE format(
        'CREATE ROLE foundry_app_staging LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
        app_password
    );
    EXECUTE format(
        'CREATE ROLE foundry_worker_staging LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
        worker_password
    );

    GRANT foundry_runtime TO foundry_app_staging;
    GRANT foundry_runtime TO foundry_worker_staging;

    CREATE TABLE foundry_security.staging_credential_handoff (
        credential_name text PRIMARY KEY,
        credential_value text NOT NULL
    );
    REVOKE ALL ON foundry_security.staging_credential_handoff FROM PUBLIC;
    INSERT INTO foundry_security.staging_credential_handoff VALUES
        ('application_password', app_password),
        ('worker_password', worker_password);
END
$provision$;

INSERT INTO foundry_security.runtime_principals
    (login_role, tenant_id, project_id, principal_type, worker_id, active)
VALUES
    ('foundry_app_staging', 'tessellatum', 'gazette-nairobi-pilot', 'application', NULL, true),
    ('foundry_worker_staging', 'tessellatum', 'gazette-nairobi-pilot', 'worker', 'gazette-render-singapore-01', true);
