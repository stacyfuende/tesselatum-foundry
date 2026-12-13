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

The factory intentionally does not create a database connection, apply
migrations, start a polling loop, or deploy a worker. A production process
still needs approved PostgreSQL connection configuration, a trusted server
credential for the route API, durable Artifact storage, receiver-side
idempotency in that API, and an operational reconciliation path for uncertain
provider outcomes. The existing local Artifact store and single shared API
token are not sufficient evidence of multi-tenant production isolation.
