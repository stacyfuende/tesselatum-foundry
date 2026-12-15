-- Tenant-scoped immutable Geo-Cell and Recipe definition catalog.
-- Apply only through an explicitly approved migration process.
BEGIN;

CREATE TABLE IF NOT EXISTS foundry_definitions (
    tenant_id text NOT NULL,
    project_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('cell', 'recipe')),
    definition_id text NOT NULL,
    version text NOT NULL,
    created_at timestamptz NOT NULL,
    created_by text NOT NULL CHECK (length(btrim(created_by)) > 0),
    checksum_sha256 char(64) NOT NULL CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (tenant_id, project_id, kind, definition_id, version),
    CHECK (payload->>'kind' = kind),
    CHECK (payload->'definition_ref'->>'definition_id' = definition_id),
    CHECK (payload->'definition_ref'->>'version' = version),
    CHECK (payload->>'created_by' = created_by),
    CHECK (payload->'checksum'->>'algorithm' = 'sha256'),
    CHECK (payload->'checksum'->>'value' = checksum_sha256)
);

CREATE INDEX IF NOT EXISTS foundry_definitions_scope_kind_idx
    ON foundry_definitions (
        tenant_id, project_id, kind, definition_id, version
    );

ALTER TABLE foundry_definitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE foundry_definitions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS foundry_definitions_tenant_project_scope ON foundry_definitions;
CREATE POLICY foundry_definitions_tenant_project_scope ON foundry_definitions
    USING (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    )
    WITH CHECK (
        tenant_id = current_setting('foundry.tenant_id', true)
        AND project_id = current_setting('foundry.project_id', true)
    );

CREATE OR REPLACE FUNCTION foundry_reject_definition_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $foundry_definition$
BEGIN
    RAISE EXCEPTION 'Foundry definitions are immutable'
        USING ERRCODE = '55000';
END;
$foundry_definition$;

DROP TRIGGER IF EXISTS foundry_definitions_immutable ON foundry_definitions;
CREATE TRIGGER foundry_definitions_immutable
    BEFORE UPDATE OR DELETE ON foundry_definitions
    FOR EACH ROW EXECUTE FUNCTION foundry_reject_definition_mutation();

DROP TRIGGER IF EXISTS foundry_definitions_no_truncate ON foundry_definitions;
CREATE TRIGGER foundry_definitions_no_truncate
    BEFORE TRUNCATE ON foundry_definitions
    FOR EACH STATEMENT EXECUTE FUNCTION foundry_reject_definition_mutation();

COMMIT;
