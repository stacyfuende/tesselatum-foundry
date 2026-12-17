# Gazette worker process runtime

The repository includes two entrypoints at
`tessellatum_foundry.execution.gazette_worker_process`:

- `foundry-gazette-worker` runs the durable worker with only a loopback worker gateway.
- `foundry-gazette-operator` runs the same worker plus the owner-authenticated operator APIs.

Operator mode starts the Jobs, Artifact and review APIs on loopback, then exposes
one bounded public API gateway. The public gateway forwards only an explicit
method/path allowlist to those private services. It has no CORS policy because
the browser must use the RouteTool same-origin Next.js BFF; it does not expose
database, Storage or worker service credentials. The internal worker gateway
remains loopback-only.

## Runtime topology

- The process claims Jobs through `PostgresJobRepository`.
- It sends each stage to a gateway bound only to `127.0.0.1`.
- The gateway resolves a server-side machine secret, verifies the live Job
  claim, and derives tenant/project scope from the claimed database row.
- Each stage gets a new tenant-scoped Foundry facade with PostgreSQL Artifact,
  Run and Definition repositories.
- Artifact bytes are stored in a private Supabase Storage bucket using the
  immutable SHA-256 object adapter.
- Route-first OSM acquisition uses the registered OpenRouteService adapter
  and bounded Overpass transport. The stage handlers remain the authority
  for which way IDs may be requested and what evidence is retained.

The internal HTTP hop uses unencrypted HTTP only over loopback. No worker
gateway listener is bound to a public interface. The route service client
continues to require HTTPS for non-loopback URLs.

## Required environment

Configure these as server-side secrets or protected environment values:

| Setting | Purpose |
| --- | --- |
| `FOUNDRY_DATABASE_URL` | PostgreSQL conninfo for the restricted application/control-plane login (member of `foundry_runtime`) |
| `FOUNDRY_WORKER_DATABASE_URL` | Separate PostgreSQL conninfo for the dedicated worker login (member of `foundry_runtime`, mapped to one worker identity) |
| `SUPABASE_URL` | Supabase project origin |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only Storage credential |
| `FOUNDRY_ARTIFACT_BUCKET` | Existing private Storage bucket |
| `ORS_API_KEY` (or existing `OPENROUTESERVICE_API_KEY`) | OpenRouteService provider credential |
| `FOUNDRY_WORKER_TOKEN` | Random machine credential, at least 32 characters |
| `FOUNDRY_WORKER_ID` | Stable worker identity |

Optional settings: `FOUNDRY_WORKER_POLL_SECONDS` (0.25–30 seconds),
`FOUNDRY_INTERNAL_GATEWAY_PORT` (default 8765),
`FOUNDRY_POSTGRES_POOL_MAX` (1–8),
`FOUNDRY_RUNTIME_ROOT`, and `FOUNDRY_OVERPASS_ENDPOINT` (HTTPS only).

Install with `pip install '.[gazette-worker]'`. Run
`foundry-gazette-worker` for a private worker-only process, or
`foundry-gazette-operator` for the combined operator API and worker process.

Operator mode additionally requires:

| Setting | Purpose |
| --- | --- |
| `SUPABASE_PUBLISHABLE_KEY` | Supabase publishable/anon key for Auth token verification |
| `FOUNDRY_OPERATOR_USER_ID` | Exact owner UUID allowlist from Supabase Auth |
| `FOUNDRY_TENANT_ID` | Server-assigned Foundry tenant scope |
| `FOUNDRY_PROJECT_ID` | Server-assigned Gazette project scope |
| `PORT` | Public operator API port supplied by the host |
| `FOUNDRY_JOBS_API_PORT` | Private Jobs API port (default 8766) |
| `FOUNDRY_ARTIFACTS_API_PORT` | Private Artifact API port (default 8767) |
| `FOUNDRY_REVIEWS_API_PORT` | Private review API port (default 8768) |
| `FOUNDRY_REVIEW_ASSERTION_SECRET` | Optional high-entropy HMAC key (at least 32 bytes); enables signed human review resume only after the matching key is provisioned in the protected database table |
| `FOUNDRY_REVIEW_ASSERTION_KEY_ID` | Optional active verifier key ID (default `review-v1`) |
| `FOUNDRY_RECONCILIATION_ASSERTION_SECRET` | Optional high-entropy HMAC key (at least 32 bytes); enables signed analyst stage-effect reconciliation only after the matching key is provisioned in the protected database table and the application login receives the restricted capability membership |
| `FOUNDRY_RECONCILIATION_ASSERTION_KEY_ID` | Optional active reconciliation verifier key ID (default `reconciliation-v1`) |

The public API exposes only `GET /v1/jobs`, `GET /v1/jobs/{id}`,
`GET /v1/jobs/{id}/events`, `POST /v1/jobs`,
`POST /v1/jobs/{id}/review`, `POST /v1/stage-effects/{id}/reconciliation`, `GET /v1/artifacts/{id}/{version}/content`,
`POST /v1/reviews/decisions`, and `GET /healthz`. All user operations
validate the Supabase access token against the configured Auth project and
then require the exact configured owner UUID. Tenant, project and actions are
fixed server-side. `user_metadata` is never used for authorization.

The process fails closed when required settings are absent or invalid. It
does not run schema migrations, create a bucket, change Storage policies, or
provision database roles.

Human review remains unavailable unless the optional signing secret is configured
and its matching key ID/secret has been provisioned in
`foundry_security.reviewer_assertion_keys`. The application database login
must be a member of both `foundry_runtime` and `foundry_reviewer_runtime`
when review signing is enabled. The worker login must not be a member of
`foundry_reviewer_runtime`. The database key is readable only by the dedicated
non-login reviewer function owner; never grant table access to either runtime
login. Provision and rotate the database and Render secrets through an
owner-controlled secret procedure. Do not put key material in migrations,
Git, SQL logs, or browser configuration. If either side is missing or
mismatched, review resume fails closed.

Analyst reconciliation is independently disabled unless its optional signer secret,
matching entry in `foundry_security.reconciliation_assertion_keys`, and
`foundry_reconciliation_runtime` membership for the application database login
are provisioned. The worker and maintenance logins must not receive that
membership. The endpoint accepts only an immutable evidence Artifact reference;
the API verifies its tenant/project scope, evidence role and checksum, extracts
the recorded provider outcome, and signs that result. Never accept a browser-
supplied result or expose the signing key. Without all dependencies, the endpoint
returns a fail-closed unavailable response.

## Database and bucket prerequisites

The database must already have the reviewed Foundry migrations for durable
Jobs, stage effects, Artifacts, Runs and Definitions. Use a dedicated
non-superuser PostgreSQL role without `BYPASSRLS`; grant only the required
schema/table privileges. Validate RLS using that exact role before any
production data is processed.

The configured Storage bucket must be private. The worker verifies the bucket metadata at startup and fails closed if the bucket is public or cannot be verified. The service-role key is restricted to this server process; it must never be included in a browser
bundle or RouteTool client response. Configure retention, backups and
region/data-residency policy before use.

## Operational limits

- The worker claims one Job and advances at most one stage per claim.
- Job and stage-effect leases remain durable in PostgreSQL.
- A gateway stage outcome that becomes ambiguous is quarantined for
  reconciliation; it is not blindly repeated.
- Worker errors are logged by exception type only; credentials, request bodies
  and provider responses are not written to logs.
- The default runtime root is temporary and contains no authoritative Artifact
  bytes. PostgreSQL and private object storage are authoritative.
- `foundry-gazette-worker` is a private worker process. `foundry-gazette-operator`
  is a web service with one public, owner-authenticated API gateway; the Jobs,
  Artifact, review and worker-gateway listeners remain on loopback.
- The combined operator runtime can be hosted in the existing free Render web
  service for a controlled pilot, but free services sleep after inactivity.
  It is not an always-on worker or a production execution guarantee. Long
  processing stages must remain bounded and recoverable through durable leases.

## Deployment gate

This is an executable composition, not proof of a configured environment.
Before a live run, verify the migration set and restricted database role,
private bucket access, Supabase Storage upload/read behavior, secret rotation,
provider quotas, OSM attribution/ODbL handling, monitoring and a controlled
end-to-end test using a non-production project. Do not run it against the
Nairobi Gazette pilot until those checks pass.
