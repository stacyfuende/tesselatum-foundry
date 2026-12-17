-- Credentials have been transferred to the existing Render service secret store.
-- Remove the temporary plaintext handoff immediately; database login passwords
-- remain stored only as PostgreSQL role verifiers.
DROP TABLE foundry_security.staging_credential_handoff;
