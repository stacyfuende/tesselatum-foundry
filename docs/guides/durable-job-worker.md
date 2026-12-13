# Durable Job worker

Foundry separates durable user-requested Jobs from immutable compute Runs. The PostgreSQL Job repository owns lifecycle, lease, checkpoint, event, and review-resume state. A worker claims a Job, advances a bounded number of registered operation stages, and commits each checkpoint before yielding or pausing for review.

## Stage-effect idempotency

Job idempotency does not make external stage effects idempotent. The PostgreSQL foundry_stage_effects ledger is the receiver-side primitive for a service that creates Runs, provider requests, acquisitions, or immutable Artifacts.

A receiver calls PostgresStageEffectLedger.begin before performing the effect, using a stable key scoped to tenant, project, operation, stage, and request fingerprint. The first caller receives an execution token. A concurrent duplicate is rejected while that lease is live. After the effect is durably published, the receiver stores the stable result using complete; subsequent same-key/same-request calls receive that original result. A changed request under the same key is a conflict.

An expired in-progress effect is moved to reconciliation_required, not automatically retried. A provider may have completed before the worker or service lost its response. The ledger supports lease heartbeats while an execution is live and an explicit reconciliation resolution that records the reconciler, evidence method/reference, and the already-existing result. Reconciliation does not rerun the provider. This is intentionally at-most-one active execution, not a claim of exactly-once provider behavior.

## Current limitations

- The stage-effect ledger and migration are implemented as a repository primitive; the existing synchronous network-route endpoints do not yet invoke it.
- Provider adapters do not yet persist provider-specific request IDs or deterministic Artifact IDs through this ledger.
- Trusted tenant/project principal resolution is still not wired into the route API composition root.
- No Job worker process entrypoint or deployment is enabled by this work.
- Do not expose the Job or stage-effect ledger through the current service-token API as if it were multi-tenant.
- Apply migrations only through the approved migration process. No live migration or deployment is implied.

## Receiver-call idempotency guard

The Gazette HTTP stage driver can be wrapped in
`IdempotentGazetteRouteStageDriver` with a configured
`PostgresStageEffectLedger`. The wrapper derives tenant, project and Job
identity from the trusted worker execution context, then records the stage
intent before issuing the HTTP request. A completed stage replays its cached
`GazetteStageResult` without calling the route API again.

The wrapper renews the Job and effect leases together whenever the underlying
driver heartbeats. If an HTTP call raises after it may have reached the route
API, the effect is moved to `reconciliation_required`; it is not retried.
Expired in-progress intents are likewise quarantined by the ledger.

This is a worker-side duplicate-call guard, not exactly-once provider
execution. It does not replace receiver-side idempotency inside the route API,
nor does it solve a remote API crash after a provider side effect but before
its own Artifact publication. A deployment must configure the PostgreSQL
ledger and wrap the driver explicitly; the existing API token is not a tenant
identity. No worker entrypoint or automatic deployment is enabled by this
adapter.

## Gazette worker composition

`create_gazette_job_worker` is the explicit composition root for the
`gazette.route.reconstruct` operation. It registers only the Gazette
operation, wraps the HTTPS route-service driver with
`IdempotentGazetteRouteStageDriver`, and uses the same configured lease
duration for the Job and stage-effect records. The worker identity is a
server-side machine identity; tenant and project scope come from the claimed
PostgreSQL Job row.

The tenant-scoped gateway runtime also exposes
`create_gazette_stage_handlers` in
`tessellatum_foundry.execution.gazette_runtime_handlers`. It composes
concrete handlers for route-candidate validation, route-first OSM source
acquisition, road review, place review, reconstruction, validation and
reporting. The caller supplies a configured `NetworkRouteWorker` to
`create_tenant_scoped_gazette_stage_executor`; source acquisition accepts
an injectable Overpass transport. The executor then creates a fresh
tenant-scoped Foundry facade from the authenticated Job scope for each stage.

The handler factory is implementation, not deployment proof. The worker
process still requires approved PostgreSQL connection configuration, trusted
machine-credential verification, durable Artifact object storage, a private
runtime-root factory, provider/network configuration and an operational
reconciliation path. The existing local Artifact store and a single shared
API token are not sufficient evidence of multi-tenant production isolation.

## PostgreSQL connection pooling

The runtime can use the bounded synchronous psycopg pool factory in
`tessellatum_foundry.storage.postgres_pool`. Install the `postgis` extra,
provide a PostgreSQL conninfo through the deployment's secret/configuration
mechanism, and compose the tenant-bound repositories with the pool's
connection context manager:

```python
from tessellatum_foundry.api.worker_runtime import (
    create_tenant_scoped_gazette_stage_executor,
)
from tessellatum_foundry.execution.gazette_runtime_handlers import (
    create_gazette_stage_handlers,
)
from tessellatum_foundry.storage.postgres_pool import (
    create_postgres_connection_pool,
)

pool = create_postgres_connection_pool(
    postgres_conninfo,
    min_size=1,
    max_size=8,
    timeout=10,
    max_waiting=32,
)
gazette_handlers = create_gazette_stage_handlers(
    overpass_transport=overpass_transport,
)
stage_executor = create_tenant_scoped_gazette_stage_executor(
    connection_factory=pool.connection,
    runtime_root=runtime_root,
    handlers=gazette_handlers,
    network_route_worker=network_route_worker,
)

# Keep the pool open for the full worker-process lifetime. Start/await the
# approved worker process using stage_executor here; close the pool only when
# that process is shutting down.
try:
    run_worker_process(stage_executor=stage_executor)
finally:
    pool.close()
```

`postgres_conninfo`, `overpass_transport`, `runtime_root`,
`network_route_worker` and the worker-process launcher are deployment-
supplied dependencies, not values or credentials to hardcode. The pool
configures psycopg dictionary rows for the PostgreSQL adapters, bounds both
open connections and waiting borrowers, and returns connections through
context-managed checkouts. Tenant/project settings remain transaction-local
and are set by each repository; a pooled connection is never itself a tenant
boundary. Use a dedicated application database role without `SUPERUSER` or
`BYPASSRLS`, grant only the required schema/table privileges, and keep
credentials/TLS settings outside source control. The factory does not apply
migrations, create database roles, or choose a hosting provider.
