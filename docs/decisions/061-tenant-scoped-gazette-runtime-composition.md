# ADR-061: Tenant-scoped execution composition for internal Gazette workers

- Status: Proposed
- Date: 2026-12-13
- Decision owners: Tessellatum Foundry

## Context

The isolated worker gateway authenticates a machine credential, resolves the active Job claim, and derives tenant/project scope from the durable Job row. The gateway composes tenant-scoped Artifact, Run and Definition repositories into one execution facade. Concrete Gazette domain handlers and the route-network adapter are separate from the trusted scope and persistence composition.

## Decision

Provide a trusted composition helper that constructs one `LocalFoundry` facade per authenticated worker stage:

- Artifact access is the `TenantScopedArtifactStore` created by the gateway authorizer.
- Run persistence is `PostgresRunRepository`, constructed from the same authenticated tenant/project scope.
- Geo-Cell and Recipe definition persistence is `PostgresDefinitionStore`, constructed from that same scope.
- The composition rejects an ArtifactStore whose fixed scope differs from the Job scope.
- The local SDK accepts injected Run and Definition stores while retaining filesystem defaults for local development.
- Gazette stage handlers are an explicit allowlist. The executor creates the scoped facade and passes it, the authenticated scope, the scoped ArtifactStore and the stage payload to the selected handler. Unknown stages fail closed.

The repository now includes `create_gazette_stage_handlers`, a concrete handler factory for all seven workflow stages: route-candidate validation, selective source acquisition, road-review gate, place-review gate, reconstruction, validation and reporting. The source-acquisition handler accepts an injectable Overpass transport and is composed with a configured `NetworkRouteWorker` for the route-first OSM selection step. The factory does not itself choose a production credential provider, object store, database deployment or worker process lifecycle.

Add a separate worker-to-gateway Gazette driver. It sends stage requests to `/v1/internal/jobs/{job_id}/stages/{stage}` using a worker credential. The gateway revalidates the live Job claim and derives scope again. The existing service-token route API worker remains available for compatibility, but the new gateway-specific worker factory does not use that path.

The worker gateway request envelope contains only `request` and `checkpoint` objects. The executor validates that envelope and passes those objects separately to the selected handler together with the scoped Foundry facade, authenticated scope and ArtifactStore. The handler returns a JSON object with `outcome`, `checkpoint_updates`, optional `artifact_refs`, `run_ids` and `detail`. The worker-side gateway driver validates this shape before the durable Job worker commits the next checkpoint.

## Security and operational boundaries

- The connection factory, worker credential resolver, object store and private runtime-root factory are trusted deployment dependencies.
- Tenant/project scope must originate from the gateway's authenticated Job claim, never request payload, headers or worker environment.
- The gateway checks live Job ownership and stage checkpoint on every request; worker credentials alone do not authorize a Job.
- The stage-effect ledger continues to quarantine ambiguous gateway calls rather than automatically repeating them.
- This decision does not supply production JWT verification, object-store credentials, deployment configuration or live migrations.
- Concrete Gazette handlers are implemented and testable, but this is not evidence that a production Gazette workflow has run. The configured `NetworkRouteWorker`, Overpass transport policy, trusted worker credentials, durable object store and process lifecycle must be supplied and verified in a controlled deployment.
- PostgreSQL RLS must be tested using the intended non-superuser, non-`BYPASSRLS` application role before production use. CI now exercises row visibility and cross-tenant insert rejection for Artifact, Run/Run-event/Validation Report and Definition persistence.
- No live database migration or service deployment is authorized by this ADR.

## Immutable object storage adapter

A private Supabase Storage adapter is available for deployments that already
operate a Supabase project. It stores Artifact bytes under SHA-256-derived
object keys, refuses overwrite, verifies an existing object before treating a
retry as successful, bounds object size and request time, and requires HTTPS.
The adapter uses a server-side service-role key and does not create buckets,
change bucket policy, or expose credentials to clients.

Before composition, provision a **private** bucket and configure
`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and
`FOUNDRY_ARTIFACT_BUCKET` as server-side secrets. Bucket provisioning,
storage policy review, database migrations, and service deployment are
separate operational actions. The adapter is not production-ready until
integration tests verify the chosen bucket policy, service role and object
retention behavior in the target Supabase project.

## Consequences

The internal gateway can host the concrete Gazette stage handlers through one tenant-scoped Foundry facade instead of an unscoped filesystem-backed runtime. The durable worker has a distinct authenticated gateway client path, separating machine-to-machine worker identity from the legacy GIS service token. Production readiness remains contingent on deployment-specific identity, storage, network-provider and process configuration, plus controlled end-to-end verification.
