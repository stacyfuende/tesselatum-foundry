-- Worker-only stage-effect capabilities. All identity and scope are derived
-- from session_user; no worker login receives table DML privileges.
GRANT SELECT, INSERT, UPDATE ON foundry_stage_effects TO foundry_worker_function_owner;

DROP POLICY IF EXISTS foundry_stage_effects_worker_function_select ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_worker_function_select ON foundry_stage_effects
    FOR SELECT TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND worker_id = foundry_security.current_worker_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_stage_effects.job_id
              AND job.tenant_id = foundry_stage_effects.tenant_id
              AND job.project_id = foundry_stage_effects.project_id
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'running'
              AND job.worker_id = foundry_security.current_worker_id()
              AND job.lease_expires_at > clock_timestamp()
        )
    );

DROP POLICY IF EXISTS foundry_stage_effects_worker_function_insert ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_worker_function_insert ON foundry_stage_effects
    FOR INSERT TO foundry_worker_function_owner
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND worker_id = foundry_security.current_worker_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND stage IN (
            'route_candidate','source_acquisition','road_review','place_review',
            'reconstruction','validation','report'
        )
        AND status = 'in_progress'
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_stage_effects.job_id
              AND job.tenant_id = foundry_stage_effects.tenant_id
              AND job.project_id = foundry_stage_effects.project_id
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'running'
              AND job.worker_id = foundry_security.current_worker_id()
              AND job.lease_expires_at > clock_timestamp()
        )
    );

DROP POLICY IF EXISTS foundry_stage_effects_worker_function_update ON foundry_stage_effects;
CREATE POLICY foundry_stage_effects_worker_function_update ON foundry_stage_effects
    FOR UPDATE TO foundry_worker_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND worker_id = foundry_security.current_worker_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_stage_effects.job_id
              AND job.tenant_id = foundry_stage_effects.tenant_id
              AND job.project_id = foundry_stage_effects.project_id
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'running'
              AND job.worker_id = foundry_security.current_worker_id()
              AND job.lease_expires_at > clock_timestamp()
        )
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND operation IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
        AND worker_id = foundry_security.current_worker_id()
        AND foundry_security.current_principal_type() = 'worker'
        AND status IN ('in_progress','succeeded','reconciliation_required')
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_stage_effects.job_id
              AND job.tenant_id = foundry_stage_effects.tenant_id
              AND job.project_id = foundry_stage_effects.project_id
              AND job.operation = 'gazette.route.reconstruct'
              AND job.status = 'running'
              AND job.worker_id = foundry_security.current_worker_id()
              AND job.lease_expires_at > clock_timestamp()
        )
    );

-- Temporary membership lets the managed postgres migration session transfer ownership.
GRANT foundry_worker_function_owner TO postgres;

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format('GRANT CREATE ON SCHEMA %I TO foundry_worker_function_owner', target_schema);

    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_begin_gazette_stage_effect(
            p_effect_id text, p_execution_token text, p_job_id text,
            p_effect_operation text, p_stage text, p_idempotency_key text, p_request_checksum text,
            p_request jsonb, p_lease_seconds integer DEFAULT 120
        )
        RETURNS SETOF foundry_stage_effects
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    existing_effect foundry_stage_effects%%ROWTYPE;
    actor_worker text := foundry_security.current_worker_id();
BEGIN
    IF foundry_security.current_principal_type() <> 'worker' OR actor_worker IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required' USING ERRCODE = '42501';
    END IF;
    IF p_effect_operation IS NULL OR p_effect_operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '22023';
    END IF;
    IF p_effect_id IS NULL OR btrim(p_effect_id) = ''
       OR p_execution_token IS NULL OR btrim(p_execution_token) = ''
       OR p_job_id IS NULL OR btrim(p_job_id) = ''
       OR p_idempotency_key IS NULL OR btrim(p_idempotency_key) = ''
       OR p_request_checksum IS NULL OR length(btrim(p_request_checksum)) <> 64
       OR p_request IS NULL OR jsonb_typeof(p_request) <> 'object'
       OR p_effect_operation IS NULL OR p_effect_operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway')
       OR p_stage NOT IN ('route_candidate','source_acquisition','road_review','place_review',
                          'reconstruction','validation','report')
       OR p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION 'Invalid stage-effect request' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM foundry_jobs AS job
        WHERE job.job_id = p_job_id
          AND job.tenant_id = foundry_security.current_tenant_id()
          AND job.project_id = foundry_security.current_project_id()
          AND job.operation = 'gazette.route.reconstruct'
          AND job.status = 'running'
          AND job.worker_id = actor_worker
          AND job.lease_expires_at > clock_timestamp()
    ) THEN
        RAISE EXCEPTION 'A live Gazette Job claim owned by this worker is required'
            USING ERRCODE = '55000';
    END IF;

    INSERT INTO foundry_stage_effects
        (effect_id,tenant_id,project_id,job_id,worker_id,operation,stage,idempotency_key,
         request_checksum,request,status,execution_token,lease_expires_at)
    VALUES (
        p_effect_id, foundry_security.current_tenant_id(),
        foundry_security.current_project_id(), p_job_id, actor_worker,
        p_effect_operation, p_stage, p_idempotency_key,
        p_request_checksum, p_request, 'in_progress', p_execution_token,
        clock_timestamp() + (p_lease_seconds * interval '1 second')
    )
    ON CONFLICT (tenant_id,project_id,operation,stage,idempotency_key) DO NOTHING
    RETURNING * INTO existing_effect;

    IF FOUND THEN
        RETURN NEXT existing_effect;
        RETURN;
    END IF;

    SELECT * INTO existing_effect
    FROM foundry_stage_effects
    WHERE tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
      AND operation = p_effect_operation
      AND stage = p_stage
      AND idempotency_key = p_idempotency_key
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Idempotency key conflicts with an inaccessible stage effect'
            USING ERRCODE = '55000';
    END IF;
    IF existing_effect.job_id <> p_job_id OR existing_effect.worker_id <> actor_worker
       OR existing_effect.operation <> p_effect_operation THEN
        RAISE EXCEPTION 'Idempotency key is bound to a different Job or worker'
            USING ERRCODE = '23505';
    END IF;
    IF btrim(existing_effect.request_checksum) <> p_request_checksum OR existing_effect.request <> p_request THEN
        RAISE EXCEPTION 'Idempotency key was reused with a different request'
            USING ERRCODE = '23505';
    END IF;
    IF existing_effect.status = 'reconciliation_required' THEN
        RAISE EXCEPTION 'Stage effect requires reconciliation before retry'
            USING ERRCODE = '55000';
    END IF;
    IF existing_effect.status = 'in_progress' AND existing_effect.lease_expires_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Stage effect already has a live execution'
            USING ERRCODE = '55000';
    END IF;
    IF existing_effect.status = 'in_progress' THEN
        UPDATE foundry_stage_effects
        SET status = 'reconciliation_required', execution_token = NULL,
            lease_expires_at = NULL,
            reconciliation_reason = 'execution_lease_expired',
            updated_at = clock_timestamp()
        WHERE effect_id = existing_effect.effect_id
        RETURNING * INTO existing_effect;
    END IF;
    RETURN NEXT existing_effect;
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_heartbeat_gazette_stage_effect(
            p_effect_id text, p_execution_token text, p_job_id text,
            p_effect_operation text, p_lease_seconds integer DEFAULT 120
        )
        RETURNS SETOF foundry_stage_effects
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    updated foundry_stage_effects%%ROWTYPE;
    actor_worker text := foundry_security.current_worker_id();
BEGIN
    IF foundry_security.current_principal_type() <> 'worker' OR actor_worker IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required' USING ERRCODE = '42501';
    END IF;
    IF p_effect_operation IS NULL OR p_effect_operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '22023';
    END IF;
    IF p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 3600 THEN
        RAISE EXCEPTION 'Lease must be between 5 and 3600 seconds' USING ERRCODE = '22023';
    END IF;
    UPDATE foundry_stage_effects AS effect
    SET lease_expires_at = clock_timestamp() + (p_lease_seconds * interval '1 second'),
        updated_at = clock_timestamp()
    WHERE effect.effect_id = p_effect_id
      AND effect.job_id = p_job_id
      AND effect.tenant_id = foundry_security.current_tenant_id()
      AND effect.project_id = foundry_security.current_project_id()
      AND effect.worker_id = actor_worker
      AND effect.operation = p_effect_operation
      AND effect.status = 'in_progress'
      AND effect.execution_token = p_execution_token
      AND effect.lease_expires_at > clock_timestamp()
      AND EXISTS (
          SELECT 1 FROM foundry_jobs AS job
          WHERE job.job_id = effect.job_id
            AND job.tenant_id = effect.tenant_id AND job.project_id = effect.project_id
            AND job.status = 'running' AND job.worker_id = actor_worker
            AND job.lease_expires_at > clock_timestamp()
      )
    RETURNING effect.* INTO updated;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Stage-effect heartbeat rejected: claim or lease is invalid'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEXT updated;
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_complete_gazette_stage_effect(
            p_effect_id text, p_execution_token text, p_job_id text,
            p_effect_operation text, p_result jsonb
        )
        RETURNS SETOF foundry_stage_effects
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    updated foundry_stage_effects%%ROWTYPE;
    actor_worker text := foundry_security.current_worker_id();
BEGIN
    IF foundry_security.current_principal_type() <> 'worker' OR actor_worker IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required' USING ERRCODE = '42501';
    END IF;
    IF p_effect_operation IS NULL OR p_effect_operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '22023';
    END IF;
    IF p_result IS NULL OR jsonb_typeof(p_result) <> 'object' THEN
        RAISE EXCEPTION 'Stage-effect result must be a JSON object' USING ERRCODE = '22023';
    END IF;
    UPDATE foundry_stage_effects AS effect
    SET status = 'succeeded', result = p_result,
        execution_token = NULL, lease_expires_at = NULL,
        reconciliation_reason = NULL, completed_at = clock_timestamp(),
        updated_at = clock_timestamp()
    WHERE effect.effect_id = p_effect_id
      AND effect.job_id = p_job_id
      AND effect.tenant_id = foundry_security.current_tenant_id()
      AND effect.project_id = foundry_security.current_project_id()
      AND effect.worker_id = actor_worker
      AND effect.operation = p_effect_operation
      AND effect.status = 'in_progress'
      AND effect.execution_token = p_execution_token
      AND effect.lease_expires_at > clock_timestamp()
      AND EXISTS (
          SELECT 1 FROM foundry_jobs AS job
          WHERE job.job_id = effect.job_id
            AND job.tenant_id = effect.tenant_id AND job.project_id = effect.project_id
            AND job.status = 'running' AND job.worker_id = actor_worker
            AND job.lease_expires_at > clock_timestamp()
      )
    RETURNING effect.* INTO updated;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Stage effect cannot be completed: claim or lease is invalid'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEXT updated;
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_quarantine_gazette_stage_effect(
            p_effect_id text, p_execution_token text, p_job_id text,
            p_effect_operation text, p_reason text
        )
        RETURNS SETOF foundry_stage_effects
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security
        AS $function$
DECLARE
    updated foundry_stage_effects%%ROWTYPE;
    actor_worker text := foundry_security.current_worker_id();
BEGIN
    IF foundry_security.current_principal_type() <> 'worker' OR actor_worker IS NULL THEN
        RAISE EXCEPTION 'Authenticated worker principal required' USING ERRCODE = '42501';
    END IF;
    IF p_effect_operation IS NULL OR p_effect_operation NOT IN ('gazette.route.reconstruct','gazette.route.reconstruct.gateway') THEN
        RAISE EXCEPTION 'Unsupported stage-effect operation' USING ERRCODE = '22023';
    END IF;
    IF p_reason IS NULL OR btrim(p_reason) = '' THEN
        RAISE EXCEPTION 'A reconciliation reason is required' USING ERRCODE = '22023';
    END IF;
    UPDATE foundry_stage_effects AS effect
    SET status = 'reconciliation_required', execution_token = NULL,
        lease_expires_at = NULL, reconciliation_reason = left(btrim(p_reason),200),
        updated_at = clock_timestamp()
    WHERE effect.effect_id = p_effect_id
      AND effect.job_id = p_job_id
      AND effect.tenant_id = foundry_security.current_tenant_id()
      AND effect.project_id = foundry_security.current_project_id()
      AND effect.worker_id = actor_worker
      AND effect.operation = p_effect_operation
      AND effect.status = 'in_progress'
      AND effect.execution_token = p_execution_token
      AND EXISTS (
          SELECT 1 FROM foundry_jobs AS job
          WHERE job.job_id = effect.job_id
            AND job.tenant_id = effect.tenant_id AND job.project_id = effect.project_id
            AND job.status = 'running' AND job.worker_id = actor_worker
            AND job.lease_expires_at > clock_timestamp()
      )
    RETURNING effect.* INTO updated;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Stage effect is not owned by this live execution'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEXT updated;
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format('ALTER FUNCTION %I.foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_complete_gazette_stage_effect(text,text,text,text,jsonb) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('ALTER FUNCTION %I.foundry_quarantine_gazette_stage_effect(text,text,text,text,text) OWNER TO foundry_worker_function_owner', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer) FROM PUBLIC', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer) FROM PUBLIC', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_complete_gazette_stage_effect(text,text,text,text,jsonb) FROM PUBLIC', target_schema);
    EXECUTE format('REVOKE ALL ON FUNCTION %I.foundry_quarantine_gazette_stage_effect(text,text,text,text,text) FROM PUBLIC', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_begin_gazette_stage_effect(text,text,text,text,text,text,text,jsonb,integer) TO foundry_runtime', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_heartbeat_gazette_stage_effect(text,text,text,text,integer) TO foundry_runtime', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_complete_gazette_stage_effect(text,text,text,text,jsonb) TO foundry_runtime', target_schema);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %I.foundry_quarantine_gazette_stage_effect(text,text,text,text,text) TO foundry_runtime', target_schema);
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_worker_function_owner', target_schema);
END
$migration$;

-- Remove temporary migration membership after all function ACL changes.
REVOKE foundry_worker_function_owner FROM postgres;

