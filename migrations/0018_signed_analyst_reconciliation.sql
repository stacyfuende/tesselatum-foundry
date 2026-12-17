-- Analyst reconciliation is a separate, signed, evidence-bound capability.
-- The API must verify the evidence against the immutable Artifact catalog before
-- minting this short-lived assertion. The database independently verifies its
-- signature, actor, scope, effect state and replay boundary.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_reconciliation_function_owner') THEN
        CREATE ROLE foundry_reconciliation_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_reconciliation_runtime') THEN
        CREATE ROLE foundry_reconciliation_runtime NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS foundry_security.reconciliation_assertion_keys (
    key_id text PRIMARY KEY,
    secret bytea NOT NULL CHECK (octet_length(secret) >= 32),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON foundry_security.reconciliation_assertion_keys FROM PUBLIC, foundry_runtime;
GRANT USAGE ON SCHEMA foundry_security TO foundry_reconciliation_function_owner;
GRANT SELECT ON foundry_security.reconciliation_assertion_keys TO foundry_reconciliation_function_owner;
GRANT foundry_security_owner TO postgres;
SET ROLE foundry_security_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_reconciliation_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_reconciliation_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_reconciliation_function_owner;
RESET ROLE;
REVOKE foundry_security_owner FROM postgres;

GRANT SELECT ON foundry_jobs TO foundry_reconciliation_function_owner;
GRANT SELECT, UPDATE ON foundry_stage_effects TO foundry_reconciliation_function_owner;
GRANT INSERT ON foundry_job_events TO foundry_reconciliation_function_owner;
GRANT USAGE, SELECT ON SEQUENCE foundry_job_events_event_id_seq TO foundry_reconciliation_function_owner;

DROP POLICY IF EXISTS foundry_jobs_reconciliation_function_select ON foundry_jobs;
CREATE POLICY foundry_jobs_reconciliation_function_select ON foundry_jobs
    FOR SELECT TO foundry_reconciliation_function_owner
    USING (tenant_id = foundry_security.current_tenant_id()
       AND project_id = foundry_security.current_project_id()
       AND foundry_security.current_principal_type() = 'application');

DROP POLICY IF EXISTS foundry_stage_effects_reconciliation_function_select ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_reconciliation_function_select ON foundry_stage_effects
    FOR SELECT TO foundry_reconciliation_function_owner
    USING (tenant_id = foundry_security.current_tenant_id()
       AND project_id = foundry_security.current_project_id()
       AND foundry_security.current_principal_type() = 'application');

DROP POLICY IF EXISTS foundry_stage_effects_reconciliation_function_update ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_reconciliation_function_update ON foundry_stage_effects
    FOR UPDATE TO foundry_reconciliation_function_owner
    USING (tenant_id = foundry_security.current_tenant_id()
       AND project_id = foundry_security.current_project_id()
       AND foundry_security.current_principal_type() = 'application'
       AND status = 'reconciliation_required')
    WITH CHECK (tenant_id = foundry_security.current_tenant_id()
       AND project_id = foundry_security.current_project_id()
       AND foundry_security.current_principal_type() = 'application'
       AND status = 'succeeded'
       AND execution_token IS NULL AND lease_expires_at IS NULL);

DROP POLICY IF EXISTS foundry_job_events_reconciliation_function_insert ON foundry_job_events;
CREATE POLICY foundry_job_events_reconciliation_function_insert ON foundry_job_events
    FOR INSERT TO foundry_reconciliation_function_owner
    WITH CHECK (worker_id IS NULL AND event_type = 'stage_effect_reconciled'
       AND EXISTS (
           SELECT 1 FROM foundry_jobs AS job
           WHERE job.job_id = foundry_job_events.job_id
             AND job.tenant_id = foundry_security.current_tenant_id()
             AND job.project_id = foundry_security.current_project_id()
       ));

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_reconciliation_function_owner TO postgres;

DO $migration$
DECLARE target_schema name := current_schema();
BEGIN
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_resolve_stage_effect_reconciliation(
            p_assertion text
        ) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security, public, extensions
        AS $function$
DECLARE
    parts text[];
    claims jsonb;
    signing_secret bytea;
    expected_signature bytea;
    expected_signature_text text;
    now_epoch bigint := floor(extract(epoch from clock_timestamp()));
    issued_at bigint;
    expires_at bigint;
    effect_row foundry_stage_effects%%ROWTYPE;
    updated_row foundry_stage_effects%%ROWTYPE;
    evidence jsonb;
    result_payload jsonb;
    actor text;
BEGIN
    IF foundry_security.current_principal_type() <> 'application'
       OR foundry_security.current_tenant_id() IS NULL
       OR foundry_security.current_project_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated application principal required' USING ERRCODE = '42501';
    END IF;
    IF p_assertion IS NULL OR length(p_assertion) > 16384 THEN
        RAISE EXCEPTION 'A bounded analyst assertion is required' USING ERRCODE = '22023';
    END IF;
    parts := string_to_array(p_assertion, '.');
    IF array_length(parts,1) <> 4 OR parts[1] <> 'v1'
       OR parts[2] IS NULL OR parts[3] IS NULL OR parts[4] IS NULL THEN
        RAISE EXCEPTION 'Analyst assertion format is invalid' USING ERRCODE = '22023';
    END IF;
    SELECT secret INTO signing_secret FROM foundry_security.reconciliation_assertion_keys
    WHERE key_id = parts[2] AND active;
    IF signing_secret IS NULL THEN
        RAISE EXCEPTION 'Analyst assertion key unavailable' USING ERRCODE = '42501';
    END IF;
    expected_signature := hmac(convert_to(parts[1] || '.' || parts[2] || '.' || parts[3], 'UTF8'), signing_secret, 'sha256');
    -- Compare canonical base64url text, not decoded bytes. PostgreSQL's base64
    -- decoder ignores unused trailing bits, so byte-only comparison can accept
    -- a changed final character that decodes to the same 32-byte signature.
    expected_signature_text := rtrim(translate(replace(encode(expected_signature, 'base64'), chr(10), ''), '+/', '-_'), '=');
    IF parts[4] IS DISTINCT FROM expected_signature_text THEN
        RAISE EXCEPTION 'Analyst assertion signature invalid' USING ERRCODE = '42501';
    END IF;
    claims := convert_from(decode(translate(parts[3], '-_', '+/') || repeat('=', (4-length(parts[3])%%4)%%4), 'base64'),'UTF8')::jsonb;
    IF claims->>'aud' <> 'foundry:stage-effect-reconciliation'
       OR claims->>'v' <> '1'
       OR COALESCE(claims->>'iss','') = '' OR COALESCE(claims->>'sub','') = ''
       OR claims->>'tenant_id' IS DISTINCT FROM foundry_security.current_tenant_id()
       OR claims->>'project_id' IS DISTINCT FROM foundry_security.current_project_id()
       OR COALESCE(claims->>'effect_id','') = ''
       OR jsonb_typeof(claims->'evidence') <> 'object'
       OR jsonb_typeof(claims->'result') <> 'object' THEN
        RAISE EXCEPTION 'Analyst assertion scope or claims invalid' USING ERRCODE = '42501';
    END IF;
    issued_at := (claims->>'iat')::bigint;
    expires_at := (claims->>'exp')::bigint;
    IF issued_at > now_epoch+30 OR expires_at <= now_epoch
       OR expires_at <= issued_at OR expires_at-issued_at > 120 THEN
        RAISE EXCEPTION 'Analyst assertion expired or invalid time bounds' USING ERRCODE = '42501';
    END IF;
    evidence := claims->'evidence';
    result_payload := claims->'result';
    IF COALESCE(evidence->>'method','') = ''
       OR COALESCE(evidence->>'reference','') = ''
       OR COALESCE(evidence->>'artifact_id','') = ''
       OR COALESCE(evidence->>'version','') = ''
       OR COALESCE(evidence->>'checksum','') !~ '^[0-9a-f]{64}
        RAISE EXCEPTION 'Evidence must bind method, reference and immutable Artifact checksum' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO effect_row FROM foundry_stage_effects
    WHERE effect_id = claims->>'effect_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND OR effect_row.status <> 'reconciliation_required' THEN
        RAISE EXCEPTION 'Stage effect is not awaiting reconciliation in this scope' USING ERRCODE = '55000';
    END IF;
    IF effect_row.operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '42501';
    END IF;
    actor := (claims->>'iss') || '|' || (claims->>'sub');
    UPDATE foundry_stage_effects
    SET status='succeeded', result=result_payload,
        reconciliation_evidence=evidence, resolved_by=actor,
        resolved_at=clock_timestamp(), reconciliation_reason=NULL,
        completed_at=clock_timestamp(), updated_at=clock_timestamp()
    WHERE effect_id=effect_row.effect_id
    RETURNING * INTO updated_row;
    INSERT INTO foundry_job_events(job_id,event_type,stage,detail)
    VALUES (effect_row.job_id,'stage_effect_reconciled',effect_row.stage,
        jsonb_build_object('effect_id',effect_row.effect_id,'actor_issuer',claims->>'iss',
            'actor_subject',claims->>'sub','evidence',evidence,
            'result_checksum',encode(digest(convert_to(result_payload::text,'UTF8'),'sha256'),'hex')));
    RETURN to_jsonb(updated_row);
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) OWNER TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) TO foundry_reconciliation_runtime', target_schema);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO foundry_reconciliation_runtime', target_schema);
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_reconciliation_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_reconciliation_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_reconciliation_function_owner','foundry_reconciliation_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
 THEN
        RAISE EXCEPTION 'Evidence must bind method, reference and immutable Artifact checksum' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO effect_row FROM foundry_stage_effects
    WHERE effect_id = claims->>'effect_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND OR effect_row.status <> 'reconciliation_required' THEN
        RAISE EXCEPTION 'Stage effect is not awaiting reconciliation in this scope' USING ERRCODE = '55000';
    END IF;
    IF effect_row.operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '42501';
    END IF;
    actor := (claims->>'iss') || '|' || (claims->>'sub');
    UPDATE foundry_stage_effects
    SET status='succeeded', result=result_payload,
        reconciliation_evidence=evidence, resolved_by=actor,
        resolved_at=clock_timestamp(), reconciliation_reason=NULL,
        completed_at=clock_timestamp(), updated_at=clock_timestamp()
    WHERE effect_id=effect_row.effect_id
    RETURNING * INTO updated_row;
    INSERT INTO foundry_job_events(job_id,event_type,stage,detail)
    VALUES (effect_row.job_id,'stage_effect_reconciled',effect_row.stage,
        jsonb_build_object('effect_id',effect_row.effect_id,'actor_issuer',claims->>'iss',
            'actor_subject',claims->>'sub','evidence',evidence,
            'result_checksum',encode(digest(convert_to(result_payload::text,'UTF8'),'sha256'),'hex')));
    RETURN to_jsonb(updated_row);
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) OWNER TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) TO foundry_reconciliation_runtime', target_schema);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO foundry_reconciliation_runtime', target_schema);
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_reconciliation_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_reconciliation_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_reconciliation_function_owner','foundry_reconciliation_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
 THEN
        RAISE EXCEPTION 'Evidence must bind method, reference and immutable Artifact checksum' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO effect_row FROM foundry_stage_effects
    WHERE effect_id = claims->>'effect_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND OR effect_row.status <> 'reconciliation_required' THEN
        RAISE EXCEPTION 'Stage effect is not awaiting reconciliation in this scope' USING ERRCODE = '55000';
    END IF;
    IF effect_row.operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '42501';
    END IF;
    actor := (claims->>'iss') || '|' || (claims->>'sub');
    UPDATE foundry_stage_effects
    SET status='succeeded', result=result_payload,
        reconciliation_evidence=evidence, resolved_by=actor,
        resolved_at=clock_timestamp(), reconciliation_reason=NULL,
        completed_at=clock_timestamp(), updated_at=clock_timestamp()
    WHERE effect_id=effect_row.effect_id
    RETURNING * INTO updated_row;
    INSERT INTO foundry_job_events(job_id,event_type,stage,detail)
    VALUES (effect_row.job_id,'stage_effect_reconciled',effect_row.stage,
        jsonb_build_object('effect_id',effect_row.effect_id,'actor_issuer',claims->>'iss',
            'actor_subject',claims->>'sub','evidence',evidence,
            'result_checksum',encode(digest(convert_to(result_payload::text,'UTF8'),'sha256'),'hex')));
    RETURN to_jsonb(updated_row);
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) OWNER TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) TO foundry_reconciliation_runtime', target_schema);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO foundry_reconciliation_runtime', target_schema);
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_reconciliation_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_reconciliation_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_reconciliation_function_owner','foundry_reconciliation_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
 THEN
        RAISE EXCEPTION 'Evidence must bind method, reference and immutable Artifact checksum' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO effect_row FROM foundry_stage_effects
    WHERE effect_id = claims->>'effect_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND OR effect_row.status <> 'reconciliation_required' THEN
        RAISE EXCEPTION 'Stage effect is not awaiting reconciliation in this scope' USING ERRCODE = '55000';
    END IF;
    IF effect_row.operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '42501';
    END IF;
    actor := (claims->>'iss') || '|' || (claims->>'sub');
    UPDATE foundry_stage_effects
    SET status='succeeded', result=result_payload,
        reconciliation_evidence=evidence, resolved_by=actor,
        resolved_at=clock_timestamp(), reconciliation_reason=NULL,
        completed_at=clock_timestamp(), updated_at=clock_timestamp()
    WHERE effect_id=effect_row.effect_id
    RETURNING * INTO updated_row;
    INSERT INTO foundry_job_events(job_id,event_type,stage,detail)
    VALUES (effect_row.job_id,'stage_effect_reconciled',effect_row.stage,
        jsonb_build_object('effect_id',effect_row.effect_id,'actor_issuer',claims->>'iss',
            'actor_subject',claims->>'sub','evidence',evidence,
            'result_checksum',encode(digest(convert_to(result_payload::text,'UTF8'),'sha256'),'hex')));
    RETURN to_jsonb(updated_row);
END
$function$
    $ddl$, target_schema, target_schema);
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) OWNER TO foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reconciliation_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) TO foundry_reconciliation_runtime', target_schema);
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO foundry_reconciliation_runtime', target_schema);
END
$migration$;


-- Revoke Supabase default EXECUTE ACLs as the function owner (the grantor).
SET ROLE foundry_reconciliation_function_owner;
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
        'REVOKE ALL ON FUNCTION %I.foundry_resolve_stage_effect_reconciliation(text) FROM PUBLIC%s',
        target_schema,
        CASE WHEN existing_roles IS NULL THEN '' ELSE ', ' || existing_roles END
    );
END
$acl$;
RESET ROLE;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_reconciliation_function_owner FROM postgres;

-- Managed Supabase does not permit ALTER ROLE here. CREATE ROLE sets these
-- attributes; reject any pre-existing role that does not already meet them.
DO $role_check$
DECLARE role_state record;
BEGIN
    FOR role_state IN SELECT * FROM pg_roles WHERE rolname IN ('foundry_reconciliation_function_owner','foundry_reconciliation_runtime') LOOP
        IF role_state.rolcanlogin OR role_state.rolsuper OR role_state.rolcreatedb
           OR role_state.rolcreaterole OR role_state.rolinherit
           OR role_state.rolreplication OR role_state.rolbypassrls THEN
            RAISE EXCEPTION '% must remain a restricted NOLOGIN role', role_state.rolname;
        END IF;
    END LOOP;
END
$role_check$;
