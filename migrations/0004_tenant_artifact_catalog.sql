-- Tenant/project-scoped immutable Artifact metadata catalog.
-- Object bytes are written first to content-addressed storage. A failed metadata
-- transaction may leave an unreferenced object; it is safe to garbage-collect
-- only after a retention window and a catalog-wide reference check.
CREATE TABLE IF NOT EXISTS foundry_artifacts (
    tenant_id text NOT NULL CHECK (length(btrim(tenant_id)) > 0),
    project_id text NOT NULL CHECK (length(btrim(project_id)) > 0),
    artifact_id text NOT NULL CHECK (length(btrim(artifact_id)) > 0),
    version text NOT NULL CHECK (length(btrim(version)) > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_by text NOT NULL CHECK (length(btrim(created_by)) > 0),
    media_type text NOT NULL CHECK (length(btrim(media_type)) >= 3),
    format text,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    checksum_sha256 char(64) NOT NULL CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    storage_provider text NOT NULL CHECK (length(btrim(storage_provider)) > 0),
    object_key text NOT NULL CHECK (length(btrim(object_key)) > 0),
    spatial jsonb,
    rights jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (tenant_id, project_id, artifact_id, version)
);
CREATE INDEX IF NOT EXISTS foundry_artifacts_scope_created_idx
    ON foundry_artifacts (tenant_id, project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS foundry_artifacts_checksum_idx
    ON foundry_artifacts (checksum_sha256);

CREATE OR REPLACE FUNCTION foundry_reject_artifact_catalog_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Artifact catalog records are immutable; create a new version.'
        USING ERRCODE = '55000';
END;
$$;
DROP TRIGGER IF EXISTS foundry_artifacts_immutable ON foundry_artifacts;
CREATE TRIGGER foundry_artifacts_immutable
    BEFORE UPDATE OR DELETE ON foundry_artifacts
    FOR EACH ROW EXECUTE FUNCTION foundry_reject_artifact_catalog_mutation();

CREATE OR REPLACE FUNCTION foundry_reject_artifact_catalog_truncate()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Artifact catalog is append-only; TRUNCATE is forbidden.'
        USING ERRCODE = '55000';
END;
$$;
DROP TRIGGER IF EXISTS foundry_artifacts_no_truncate ON foundry_artifacts;
CREATE TRIGGER foundry_artifacts_no_truncate
    BEFORE TRUNCATE ON foundry_artifacts
    FOR EACH STATEMENT EXECUTE FUNCTION foundry_reject_artifact_catalog_truncate();

-- Enforce tenant/project isolation in PostgreSQL as well as in repository predicates.
-- The transaction-local settings are set by PostgresArtifactCatalog for each operation.
ALTER TABLE foundry_artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_artifacts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_artifacts_tenant_project_isolation ON foundry_artifacts;
CREATE POLICY foundry_artifacts_tenant_project_isolation
    ON foundry_artifacts
    USING (
        tenant_id = NULLIF(current_setting('foundry.tenant_id', true), '')
        AND project_id = NULLIF(current_setting('foundry.project_id', true), '')
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('foundry.tenant_id', true), '')
        AND project_id = NULLIF(current_setting('foundry.project_id', true), '')
    );
