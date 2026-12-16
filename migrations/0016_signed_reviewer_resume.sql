-- Human review is a separate, signed capability. The shared application
-- database login cannot invent a reviewer subject or bypass this assertion.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_reviewer_function_owner') THEN
        CREATE ROLE foundry_reviewer_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

ALTER ROLE foundry_reviewer_function_owner NOLOGIN NOSUPERUSER NOCREATEDB
    NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;

DO $
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'foundry_reviewer_runtime') THEN
        CREATE ROLE foundry_reviewer_runtime NOLOGIN NOSUPERUSER NOCREATEDB
            NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$;

ALTER ROLE foundry_reviewer_runtime NOLOGIN NOSUPERUSER NOCREATEDB
    NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;

CREATE TABLE IF NOT EXISTS foundry_security.reviewer_assertion_keys (
    key_id text PRIMARY KEY,
    secret bytea NOT NULL CHECK (octet_length(secret) >= 32),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON foundry_security.reviewer_assertion_keys FROM PUBLIC;
REVOKE ALL ON foundry_security.reviewer_assertion_keys FROM foundry_runtime;
GRANT USAGE ON SCHEMA foundry_security TO foundry_reviewer_function_owner;
GRANT SELECT ON foundry_security.reviewer_assertion_keys TO foundry_reviewer_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_tenant_id() TO foundry_reviewer_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_project_id() TO foundry_reviewer_function_owner;
GRANT EXECUTE ON FUNCTION foundry_security.current_principal_type() TO foundry_reviewer_function_owner;

GRANT SELECT, UPDATE ON foundry_jobs TO foundry_reviewer_function_owner;
GRANT SELECT, INSERT ON foundry_job_events TO foundry_reviewer_function_owner;
GRANT USAGE, SELECT ON SEQUENCE foundry_job_events_event_id_seq TO foundry_reviewer_function_owner;

DROP POLICY IF EXISTS foundry_jobs_reviewer_function_select ON foundry_jobs;
CREATE POLICY foundry_jobs_reviewer_function_select ON foundry_jobs
    FOR SELECT TO foundry_reviewer_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'application'
    );

DROP POLICY IF EXISTS foundry_jobs_reviewer_function_update ON foundry_jobs;
CREATE POLICY foundry_jobs_reviewer_function_update ON foundry_jobs
    FOR UPDATE TO foundry_reviewer_function_owner
    USING (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'application'
        AND status = 'waiting_for_review'
    )
    WITH CHECK (
        tenant_id = foundry_security.current_tenant_id()
        AND project_id = foundry_security.current_project_id()
        AND foundry_security.current_principal_type() = 'application'
        AND status = 'queued'
        AND worker_id IS NULL
        AND lease_expires_at IS NULL
    );

DROP POLICY IF EXISTS foundry_job_events_reviewer_function_insert ON foundry_job_events;
CREATE POLICY foundry_job_events_reviewer_function_insert ON foundry_job_events
    FOR INSERT TO foundry_reviewer_function_owner
    WITH CHECK (
        worker_id IS NULL
        AND event_type = 'job_review_resumed'
        AND EXISTS (
            SELECT 1 FROM foundry_jobs AS job
            WHERE job.job_id = foundry_job_events.job_id
              AND job.tenant_id = foundry_security.current_tenant_id()
              AND job.project_id = foundry_security.current_project_id()
        )
    );

DO $migration$
DECLARE
    target_schema name := current_schema();
BEGIN
    EXECUTE format($ddl$
        CREATE OR REPLACE FUNCTION %I.foundry_resume_gazette_review_job(
            p_assertion text
        )
        RETURNS jsonb
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, %I, foundry_security, public, extensions
        AS $function$
DECLARE
    parts text[];
    claims jsonb;
    signing_secret bytea;
    supplied_signature bytea;
    expected_signature bytea;
    encoded_payload text;
    current_epoch bigint := floor(extract(epoch from clock_timestamp()));
    issued_at bigint;
    expires_at bigint;
    job_row foundry_jobs%%ROWTYPE;
    queue_ref jsonb;
    decision_ref jsonb;
    checkpoint_field text;
    decision_field text;
    next_stage text;
    updated_checkpoint jsonb;
    updated_artifacts jsonb;
    updated_job foundry_jobs%%ROWTYPE;
BEGIN
    IF foundry_security.current_principal_type() <> 'application'
       OR foundry_security.current_tenant_id() IS NULL
       OR foundry_security.current_project_id() IS NULL THEN
        RAISE EXCEPTION 'Authenticated application principal required'
            USING ERRCODE = '42501';
    END IF;
    IF p_assertion IS NULL OR length(p_assertion) > 16384 THEN
        RAISE EXCEPTION 'A bounded reviewer assertion is required'
            USING ERRCODE = '22023';
    END IF;

    parts := string_to_array(p_assertion, '.');
    IF array_length(parts, 1) <> 4 OR parts[1] <> 'v1'
       OR parts[2] IS NULL OR parts[3] IS NULL OR parts[4] IS NULL THEN
        RAISE EXCEPTION 'Reviewer assertion format is invalid'
            USING ERRCODE = '22023';
    END IF;

    SELECT secret INTO signing_secret
    FROM foundry_security.reviewer_assertion_keys
    WHERE key_id = parts[2] AND active;
    IF signing_secret IS NULL THEN
        RAISE EXCEPTION 'Reviewer assertion key is unavailable'
            USING ERRCODE = '42501';
    END IF;

    expected_signature := hmac(
        convert_to(parts[1] || '.' || parts[2] || '.' || parts[3], 'UTF8'),
        signing_secret,
        'sha256'
    );
    supplied_signature := decode(
        translate(parts[4], '-_', '+/') ||
        repeat('=', (4 - length(parts[4]) %% 4) %% 4),
        'base64'
    );
    IF expected_signature <> supplied_signature THEN
        RAISE EXCEPTION 'Reviewer assertion signature is invalid'
            USING ERRCODE = '42501';
    END IF;

    encoded_payload := parts[3];
    claims := convert_from(
        decode(
            translate(encoded_payload, '-_', '+/') ||
            repeat('=', (4 - length(encoded_payload) %% 4) %% 4),
            'base64'
        ),
        'UTF8'
    )::jsonb;

    IF claims->>'aud' <> 'foundry:gazette-review-resume'
       OR claims->>'v' <> '1'
       OR COALESCE(claims->>'iss', '') = ''
       OR COALESCE(claims->>'sub', '') = ''
       OR claims->>'tenant_id' IS DISTINCT FROM foundry_security.current_tenant_id()
       OR claims->>'project_id' IS DISTINCT FROM foundry_security.current_project_id()
       OR COALESCE(claims->>'job_id', '') = '' THEN
        RAISE EXCEPTION 'Reviewer assertion scope or audience is invalid'
            USING ERRCODE = '42501';
    END IF;

    issued_at := (claims->>'iat')::bigint;
    expires_at := (claims->>'exp')::bigint;
    IF issued_at > current_epoch + 30 OR expires_at <= current_epoch
       OR expires_at <= issued_at OR expires_at - issued_at > 120 THEN
        RAISE EXCEPTION 'Reviewer assertion is expired or has invalid time bounds'
            USING ERRCODE = '42501';
    END IF;

    queue_ref := claims->'queue_artifact';
    decision_ref := claims->'decision_artifact';
    IF jsonb_typeof(queue_ref) <> 'object'
       OR jsonb_typeof(decision_ref) <> 'object'
       OR queue_ref->>'artifact_id' IS NULL
       OR queue_ref->>'version' IS NULL
       OR queue_ref->>'checksum' IS NULL
       OR queue_ref->>'checksum' !~ '^[0-9a-f]{64} EXCEPTION 'Reviewer assertion Artifact references are invalid'
            USING ERRCODE = '22023';
    END IF;

    SELECT * INTO job_row
    FROM foundry_jobs
    WHERE job_id = claims->>'job_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Review Job was not found'
            USING ERRCODE = 'P0002';
    END IF;
    IF job_row.operation <> 'gazette.route.reconstruct'
       OR job_row.status <> 'waiting_for_review' THEN
        RAISE EXCEPTION 'Job is not waiting for review'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->>'waiting_at_stage' = 'road_review' THEN
        checkpoint_field := 'road_review_queue';
        decision_field := 'road_review_decision';
        next_stage := 'place_review';
    ELSIF job_row.checkpoint->>'waiting_at_stage' = 'place_review' THEN
        checkpoint_field := 'place_review_queue';
        decision_field := 'place_review_decision';
        next_stage := 'reconstruction';
    ELSE
        RAISE EXCEPTION 'Job is not paused at a supported review gate'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->checkpoint_field IS DISTINCT FROM queue_ref
       OR job_row.checkpoint->decision_field IS NOT NULL THEN
        RAISE EXCEPTION 'Review decision does not match the active queue snapshot'
            USING ERRCODE = '55000';
    END IF;

    updated_checkpoint := job_row.checkpoint ||
        jsonb_build_object(
            decision_field, decision_ref,
            'next_stage', next_stage,
            'review_resume', jsonb_build_object(
                'reviewer_subject', claims->>'iss' || '|' || claims->>'sub',
                'reviewed_queue_artifact', queue_ref
            )
        );
    updated_artifacts := COALESCE(job_row.artifact_refs, '[]'::jsonb);
    IF NOT updated_artifacts @> jsonb_build_array(decision_ref) THEN
        updated_artifacts := updated_artifacts || jsonb_build_array(decision_ref);
    END IF;

    UPDATE foundry_jobs
    SET status = 'queued',
        checkpoint = updated_checkpoint,
        artifact_refs = updated_artifacts,
        worker_id = NULL,
        lease_expires_at = NULL,
        heartbeat_at = NULL,
        finished_at = NULL,
        updated_at = clock_timestamp()
    WHERE job_id = job_row.job_id
    RETURNING * INTO updated_job;

    INSERT INTO foundry_job_events(job_id, event_type, stage, detail)
    VALUES (
        updated_job.job_id,
        'job_review_resumed',
        job_row.checkpoint->>'waiting_at_stage',
        jsonb_build_object(
            'reviewer_issuer', claims->>'iss',
            'reviewer_subject', claims->>'sub',
            'queue_artifact', queue_ref,
            'decision_artifact', decision_ref,
            'next_stage', next_stage
        )
    );

    RETURN to_jsonb(updated_job);
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'ALTER FUNCTION %I.foundry_resume_gazette_review_job(text) OWNER TO foundry_reviewer_function_owner',
        target_schema
    );
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_resume_gazette_review_job(text) FROM PUBLIC',
        target_schema
    );
    EXECUTE format(
        'GRANT EXECUTE ON FUNCTION %I.foundry_resume_gazette_review_job(text) TO foundry_reviewer_runtime',
        target_schema
    );
END
$migration$;
       OR decision_ref->>'artifact_id' IS NULL
       OR decision_ref->>'version' IS NULL
       OR decision_ref->>'checksum' IS NULL
       OR decision_ref->>'checksum' !~ '^[0-9a-f]{64} EXCEPTION 'Reviewer assertion Artifact references are invalid'
            USING ERRCODE = '22023';
    END IF;

    SELECT * INTO job_row
    FROM foundry_jobs
    WHERE job_id = claims->>'job_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Review Job was not found'
            USING ERRCODE = 'P0002';
    END IF;
    IF job_row.operation <> 'gazette.route.reconstruct'
       OR job_row.status <> 'waiting_for_review' THEN
        RAISE EXCEPTION 'Job is not waiting for review'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->>'waiting_at_stage' = 'road_review' THEN
        checkpoint_field := 'road_review_queue';
        decision_field := 'road_review_decision';
        next_stage := 'place_review';
    ELSIF job_row.checkpoint->>'waiting_at_stage' = 'place_review' THEN
        checkpoint_field := 'place_review_queue';
        decision_field := 'place_review_decision';
        next_stage := 'reconstruction';
    ELSE
        RAISE EXCEPTION 'Job is not paused at a supported review gate'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->checkpoint_field IS DISTINCT FROM queue_ref
       OR job_row.checkpoint->decision_field IS NOT NULL THEN
        RAISE EXCEPTION 'Review decision does not match the active queue snapshot'
            USING ERRCODE = '55000';
    END IF;

    updated_checkpoint := job_row.checkpoint ||
        jsonb_build_object(
            decision_field, decision_ref,
            'next_stage', next_stage,
            'review_resume', jsonb_build_object(
                'reviewer_subject', claims->>'iss' || '|' || claims->>'sub',
                'reviewed_queue_artifact', queue_ref
            )
        );
    updated_artifacts := COALESCE(job_row.artifact_refs, '[]'::jsonb);
    IF NOT updated_artifacts @> jsonb_build_array(decision_ref) THEN
        updated_artifacts := updated_artifacts || jsonb_build_array(decision_ref);
    END IF;

    UPDATE foundry_jobs
    SET status = 'queued',
        checkpoint = updated_checkpoint,
        artifact_refs = updated_artifacts,
        worker_id = NULL,
        lease_expires_at = NULL,
        heartbeat_at = NULL,
        finished_at = NULL,
        updated_at = clock_timestamp()
    WHERE job_id = job_row.job_id
    RETURNING * INTO updated_job;

    INSERT INTO foundry_job_events(job_id, event_type, stage, detail)
    VALUES (
        updated_job.job_id,
        'job_review_resumed',
        job_row.checkpoint->>'waiting_at_stage',
        jsonb_build_object(
            'reviewer_issuer', claims->>'iss',
            'reviewer_subject', claims->>'sub',
            'queue_artifact', queue_ref,
            'decision_artifact', decision_ref,
            'next_stage', next_stage
        )
    );

    RETURN to_jsonb(updated_job);
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'ALTER FUNCTION %I.foundry_resume_gazette_review_job(text) OWNER TO foundry_reviewer_function_owner',
        target_schema
    );
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_resume_gazette_review_job(text) FROM PUBLIC',
        target_schema
    );
    EXECUTE format(
        'GRANT EXECUTE ON FUNCTION %I.foundry_resume_gazette_review_job(text) TO foundry_reviewer_runtime',
        target_schema
    );
END
$migration$; THEN
        RAISE EXCEPTION 'Reviewer assertion Artifact references are invalid'
            USING ERRCODE = '22023';
    END IF;

    SELECT * INTO job_row
    FROM foundry_jobs
    WHERE job_id = claims->>'job_id'
      AND tenant_id = foundry_security.current_tenant_id()
      AND project_id = foundry_security.current_project_id()
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Review Job was not found'
            USING ERRCODE = 'P0002';
    END IF;
    IF job_row.operation <> 'gazette.route.reconstruct'
       OR job_row.status <> 'waiting_for_review' THEN
        RAISE EXCEPTION 'Job is not waiting for review'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->>'waiting_at_stage' = 'road_review' THEN
        checkpoint_field := 'road_review_queue';
        decision_field := 'road_review_decision';
        next_stage := 'place_review';
    ELSIF job_row.checkpoint->>'waiting_at_stage' = 'place_review' THEN
        checkpoint_field := 'place_review_queue';
        decision_field := 'place_review_decision';
        next_stage := 'reconstruction';
    ELSE
        RAISE EXCEPTION 'Job is not paused at a supported review gate'
            USING ERRCODE = '55000';
    END IF;

    IF job_row.checkpoint->checkpoint_field IS DISTINCT FROM queue_ref
       OR job_row.checkpoint->decision_field IS NOT NULL THEN
        RAISE EXCEPTION 'Review decision does not match the active queue snapshot'
            USING ERRCODE = '55000';
    END IF;

    updated_checkpoint := job_row.checkpoint ||
        jsonb_build_object(
            decision_field, decision_ref,
            'next_stage', next_stage,
            'review_resume', jsonb_build_object(
                'reviewer_subject', claims->>'iss' || '|' || claims->>'sub',
                'reviewed_queue_artifact', queue_ref
            )
        );
    updated_artifacts := COALESCE(job_row.artifact_refs, '[]'::jsonb);
    IF NOT updated_artifacts @> jsonb_build_array(decision_ref) THEN
        updated_artifacts := updated_artifacts || jsonb_build_array(decision_ref);
    END IF;

    UPDATE foundry_jobs
    SET status = 'queued',
        checkpoint = updated_checkpoint,
        artifact_refs = updated_artifacts,
        worker_id = NULL,
        lease_expires_at = NULL,
        heartbeat_at = NULL,
        finished_at = NULL,
        updated_at = clock_timestamp()
    WHERE job_id = job_row.job_id
    RETURNING * INTO updated_job;

    INSERT INTO foundry_job_events(job_id, event_type, stage, detail)
    VALUES (
        updated_job.job_id,
        'job_review_resumed',
        job_row.checkpoint->>'waiting_at_stage',
        jsonb_build_object(
            'reviewer_issuer', claims->>'iss',
            'reviewer_subject', claims->>'sub',
            'queue_artifact', queue_ref,
            'decision_artifact', decision_ref,
            'next_stage', next_stage
        )
    );

    RETURN to_jsonb(updated_job);
END
$function$
    $ddl$, target_schema, target_schema);

    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'ALTER FUNCTION %I.foundry_resume_gazette_review_job(text) OWNER TO foundry_reviewer_function_owner',
        target_schema
    );
    EXECUTE format('REVOKE CREATE ON SCHEMA %I FROM foundry_reviewer_function_owner', target_schema);
    EXECUTE format(
        'REVOKE ALL ON FUNCTION %I.foundry_resume_gazette_review_job(text) FROM PUBLIC',
        target_schema
    );
    EXECUTE format(
        'GRANT EXECUTE ON FUNCTION %I.foundry_resume_gazette_review_job(text) TO foundry_reviewer_runtime',
        target_schema
    );
END
$migration$;