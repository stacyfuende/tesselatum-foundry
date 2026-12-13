# Tenant-scoped Artifact content API

Foundry exposes a separate read-only HTTP boundary for the immutable evidence
needed by an operator interface:

`GET /v1/artifacts/{artifact_id}/{version}/content`

The API is created with
`create_artifact_content_server(principal_resolver=..., artifact_catalog=...)`.
The host must supply a PrincipalResolver that validates the access token and
resolves authoritative issuer, audience, expiry, tenant and project membership.
The request requires the explicit `artifacts:read` action. Tenant and project
are taken only from the verified AuthenticatedPrincipal; caller-supplied scope
is never accepted.

The endpoint asks PostgresArtifactCatalog for the exact Artifact version using
both tenant and project predicates, then reads the content through the catalog's
integrity-checked object-store adapter. Only JSON and Foundry spatial
FeatureCollection JSON are returned. The response includes the exact Artifact
ID, version and SHA-256 checksum in headers and uses `Cache-Control: no-store`.
Unknown or out-of-scope Artifact versions return the same 404 response.

This endpoint is distinct from the legacy network-route service-token API and
the internal worker gateway. It is intended to sit behind the trusted
application ingress and a production PrincipalResolver. It is not safe to
expose the legacy shared service token to a browser. The browser must present
its user access token to this tenant-scoped boundary.

## Current limits

- This is a read-only Artifact-content boundary. It does not create review
  decisions or resume Jobs.
- The caller must already know the exact Artifact ID and version from an
  authorized Job checkpoint or event.
- The host must configure production JWT/JWKS or token-introspection
  validation; the Foundry contract does not guess an identity provider.
- Production PostgreSQL and object-store adapters, network ingress, CORS and
  deployment wiring remain host responsibilities.
- No live database migration, service deployment or public exposure is implied.
