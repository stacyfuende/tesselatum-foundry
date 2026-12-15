# Durable Job worker

Foundry separates durable user-requested Jobs from immutable compute Runs. The PostgreSQL Job repository owns lifecycle, lease, checkpoint, event and review-resume state. A worker claims a Job, advances one bounded registered operation stage, and commits each checkpoint before yielding or pausing for review.

## Gazette operation

The `gazette.route.reconstruct` operation runs eight ordered stages:

1. `route_candidate` — parse the supplied Gazette notice text, validate the selected route direction and ordered WGS84 stop points, and archive the input snapshot.
2. `place_gazetteer_acquisition` — query exact named origin, destination, junction and landmark references inside a bounded area derived from the route stops. Archive raw OSM response, manifest, place candidates and the resolved parsed route. Named RouteTool stops remain separately attributed user-supplied candidates.
3. `source_acquisition` — execute the registered network-route capability, extract its returned OSM way IDs, and query only those ways, referencing turn-restriction relations and member ways. Archive raw response, derived road features, restrictions and acquisition manifest.
4. `road_review` — create a direction-specific road candidate queue and pause for a trusted analyst decision.
5. `place_review` — create a place identity queue and pause. Selecting a place and separately approving its coordinates as a geometry anchor are distinct decisions.
6. `reconstruction` — verify both immutable decision snapshots and their parent queues, then construct geometry only from reviewed road candidates and separately approved place anchors.
7. `validation` — independently check source coverage, anchor passage/order, graph continuity, direction, access evidence and supported turn restrictions.
8. `report` — archive the workflow summary and link candidate geometry, reconstruction and validation reports. Completion does not approve the route.

Missing Gazette instructions, missing OSM results and unresolved road/place references remain unresolved. They are not inferred from the opposite direction or replaced with invented geometry. An empty place result is retained as an explicit unresolved gazetteer so the review queue can report the gap.

## Stage-effect idempotency

Job idempotency does not make external stage effects idempotent. The PostgreSQL `foundry_stage_effects` ledger records stage intent before an external effect. A concurrent duplicate is rejected while its lease is live. After the result is durably published, the stable result is stored and same-key/same-request calls replay it; a changed request under the same key is a conflict.

An expired in-progress effect moves to `reconciliation_required`, not automatic retry. A provider may have completed before the worker or service lost its response. Reconciliation records the reconciler and evidence for an already-existing result; it does not repeat the provider call. This is at-most-one active execution, not a claim of exactly-once provider behavior.

The Gazette worker uses a worker-side idempotency guard and a separate receiver-side ledger at the loopback worker gateway. Both derive tenant/project scope from the claimed PostgreSQL Job. The process periodically recovers expired Job leases; ambiguous external effects remain quarantined for reconciliation.

## Runtime composition

Two commands are available:

- `foundry-gazette-worker` runs the durable worker with a loopback-only internal gateway.
- `foundry-gazette-operator` runs the same worker plus owner-authenticated Jobs, Artifact-content and review APIs behind one public, bounded API gateway. The domain API servers and worker gateway remain on loopback.

The operator resolver validates each Supabase access token against the configured Supabase Auth project and allows only the exact server-configured owner UUID. Tenant, project and actions are assigned by server configuration; browser claims and `user_metadata` are ignored. The public gateway has a strict method/path allowlist and no CORS. RouteTool must call it through a server-side BFF.

The runtime uses PostgreSQL for Jobs, Runs, Definitions and Artifact metadata, and a private Supabase Storage bucket for immutable Artifact bytes. Startup verifies the bucket metadata reports `public=false`. The worker's HTTP hop is plain HTTP only over loopback; public traffic is served by the host over HTTPS.

## Required configuration

Worker and storage configuration:

- `FOUNDRY_DATABASE_URL`
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY` (server-only)
- `FOUNDRY_ARTIFACT_BUCKET` (pre-existing private bucket)
- `ORS_API_KEY`
- `FOUNDRY_WORKER_TOKEN` (random machine credential, at least 32 characters)
- `FOUNDRY_WORKER_ID`

Operator mode additionally requires:

- `SUPABASE_PUBLISHABLE_KEY` (the existing anon key is compatible)
- `FOUNDRY_OPERATOR_USER_ID` (owner UUID from Supabase Auth)
- `FOUNDRY_TENANT_ID`
- `FOUNDRY_PROJECT_ID`
- `PORT` (public operator API port supplied by the host)

Optional bounded settings include `FOUNDRY_WORKER_POLL_SECONDS`,
`FOUNDRY_INTERNAL_GATEWAY_PORT`, `FOUNDRY_POSTGRES_POOL_MAX`,
`FOUNDRY_JOBS_API_PORT`, `FOUNDRY_ARTIFACTS_API_PORT`,
`FOUNDRY_REVIEWS_API_PORT`, `FOUNDRY_RUNTIME_ROOT` and
`FOUNDRY_OVERPASS_ENDPOINT`.

Install with `pip install '.[gazette-worker]'`. The worker process fails closed when mandatory settings are absent or invalid. It does not run migrations, create buckets, change Storage policies, create database roles or provision infrastructure.

## Deployment and cost boundary

The combined operator runtime has a Dockerfile at
`workers/gazette_operator_runtime/Dockerfile`. It can be used with the existing
free Render web service for a controlled pilot, avoiding an additional paid
service. A free web service sleeps after inactivity; it is not an always-on
worker or a production execution guarantee. Durable leases and reconciliation
make interrupted work recoverable, but do not turn a sleeping service into an
availability SLA.

Before a live pilot, verify the approved Foundry migration set, restricted
non-superuser database role without `BYPASSRLS`, tenant isolation using that
role, private bucket access and retention, provider quotas, OSM attribution/
ODbL obligations, monitoring, secret rotation and an end-to-end non-production
test. No migration, bucket creation, secret change, service reconfiguration or
deployment is performed by this code change.
