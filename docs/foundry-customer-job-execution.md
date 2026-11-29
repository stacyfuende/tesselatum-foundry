# Foundry customer-job execution adapter

**Status:** Python intake and leased worker orchestration implemented on the feature branch. No hosted API, production worker, or approved durable object-store provider is connected.

## Flow

1. The authenticated API layer supplies trusted `tenant_id` and `actor_id`; the request body cannot override either.
2. `submit_customer_product_job` stages source bytes through the `ObjectStore` interface under an opaque tenant namespace.
3. The staged bytes are checked against the store receipt. The repository receives only the validated customer request metadata, object key, SHA-256 and byte count.
4. `PostgresJobRepository.submit` creates an idempotent queued job and its initial event. The source checksum is part of the canonical request envelope.
5. A worker claims one job using the repository's atomic lease operation. A heartbeat renews the lease while spatial processing runs.
6. The worker fetches the source object with a byte limit, re-verifies its checksum, and invokes the existing `run_customer_spatial_product` pipeline using the tenant runtime.
7. Only a product with `status == "delivered"` and ZIP bytes within both the worker and tenant-runtime export limits is published. The ZIP is stored immutably, verified, registered in `foundry.artifacts`, and referenced by the completion manifest.
8. Completion, failure and retry transitions remain lease-token fenced. Error metadata records an exception class code only, not raw traces, customer data, paths or credentials.

## Existing pipeline preserved

The worker calls the same `run_customer_spatial_product` function used by the synchronous customer endpoint. It does not create a second product engine, accept customer-supplied capabilities, templates or execution graphs, or bypass the existing acceptance and delivery checks.

The existing synchronous `POST /v1/products` endpoint is unchanged. An additive authenticated API server factory for async submission, tenant-scoped status/events, and verified artifact download is implemented, but it is not wired into production hosting or identity infrastructure.

## Idempotency and recovery

- Source object keys include both the idempotency-key digest and source-content digest. Re-submitting the same request is an immutable replay; changing source bytes produces a different staged key and is then rejected by the repository's semantic idempotency check.
- Output objects are content-addressed by SHA-256 of the ZIP bytes. Identical retry output reuses the same immutable key; a different ZIP from a retry gets a different key and cannot overwrite prior bytes.\n- Artifact metadata insertion is idempotent for an existing tenant/object-key pair only when all material metadata matches. A conflicting reuse is rejected.
- A crash after output upload but before job completion can safely retry the same immutable output key and artifact metadata.
- A stale worker cannot complete/fail a job after its lease expires or changes. If lease renewal fails, final repository fencing remains authoritative.
- Retry scheduling and exhausted-attempt behavior remain owned by `PostgresJobRepository`.

## Boundaries that remain open

This implementation is an orchestration adapter, not a hosted service:

- `InMemoryObjectStore` is test-only. No real cloud bucket or provider has been selected or provisioned.
- `LocalTenantRuntimeResolver` remains process-local and filesystem-backed. A hosted multi-worker deployment needs durable tenant runtime/artifact storage or a reviewed adapter with equivalent persistence and isolation.
- The job worker needs a hosting process and private credentials/network configuration. No Vercel deployment or Supabase Data API exposure is enabled by this change.
- Production identity integration, hosting/wiring, rate limits, retention/cleanup, observability, backups, and operational recovery procedures remain open. The API factory exists and enforces tenant-scoped authorization through its supplied authentication callback; it is not yet deployed.
- The existing synchronous endpoint must remain available until a deliberate compatibility migration is separately approved.

## Local verification

The new tests use the in-memory store and fakes to verify source staging, checksum metadata, reuse of the existing pipeline contract, verified ZIP publication, artifact registration and refusal to publish rejected products. Postgres lifecycle and idempotency tests remain covered by the existing ephemeral-Postgres CI job.


## Runtime composition adapter

`worker.runtime_adapter.adapt_local_foundry_runtime` maps the existing `LocalFoundry` artifact store, capability registry, recipe service, and contracts into the async worker's expected runtime shape. It does not instantiate a second engine or silently choose templates. Reviewed `cell_templates` and `output_bindings` must be supplied explicitly by the caller; the adapter validates that both are non-empty and preserves the original service instances.

The existing `LocalTenantRuntimeResolver` now composes its approved Nairobi site-standardization templates and output bindings through this adapter. This bridges and wires the Python interface contract, but the resolver is backed by local filesystem roots and remains process-local; it is not suitable as durable multi-worker hosting without a separate storage/isolation design.
