# Durable Job queue tenant isolation remediation

Status: design checkpoint; not approved for deployment.

## Findings

The current `PostgresJobRepository` uses tenant/project predicates for owner-facing reads and updates, but PostgreSQL does not enforce those predicates as a security boundary. Migrations 0001-0004 create Jobs, Job Events, and Stage Effects without RLS. Migrations 0005-0006 protect Runs and Definitions only.

The worker has two distinct access patterns:

1. Queue coordination: claim queued work, recover expired leases, and resolve a live claim to its authoritative tenant/project scope.
2. Tenant operations: read and mutate a specific Job, append/read its events, and manage stage-effect idempotency.

These must not share broad table privileges.

## Critical RLS trust boundary

A policy that trusts only `current_setting('foundry.tenant_id')` and `current_setting('foundry.project_id')` is not a sufficient database security boundary when the runtime role can issue arbitrary SQL: a caller can set custom PostgreSQL GUC values itself. Transaction-local settings remain useful for scoping and defence in depth, but they must not be treated as proof of tenant identity.

Likewise, a SECURITY DEFINER function that accepts an arbitrary tenant ID, project ID, worker ID, or job ID and then returns data merely moves the vulnerability into the function.

Before implementation, choose and test one non-forgeable trust model:

- **Per-tenant database principals:** tenant identity comes from the authenticated database role, with narrowly scoped membership and no ability for the shared runtime role to assume arbitrary tenant roles; or
- **Signed, short-lived scope assertions:** a trusted gateway issues assertions bound to tenant, project, job, worker, audience, and expiry. PostgreSQL validates the signature using a verification key unavailable for modification/read by the runtime role. The runtime can present but cannot mint or alter assertions.

The worker's claim-resolution path must also bind to an authenticated worker principal. A caller-supplied `worker_id` alone is not authentication. Claim and recovery entry points must be separately privileged and return only the minimum data needed.

## Required design

- Enable and FORCE RLS on `foundry_jobs`, `foundry_job_events`, and `foundry_stage_effects`.
- Owner-facing operations must execute inside a transaction that establishes the verified tenant/project scope; retain explicit SQL predicates as defence in depth.
- Queue coordination must use narrowly scoped database entry points. A claim operation should return only a minimal claim envelope (job ID, authenticated worker identity, lease expiry and opaque claim identifier), not the tenant payload. The worker then resolves the claim through a separate trusted entry point which returns scope only after validating the live lease and authenticated worker identity.
- Lease recovery must be a bounded operation that changes only expired running rows, clears the lease, increments attempt, and appends an immutable event atomically.
- Stage-effect methods must be bound to the verified scope derived from the authenticated live Job claim. Effect-ID-only heartbeat/complete calls must validate both scope and execution token and unexpired lease.
- Runtime role must be non-superuser, NOBYPASSRLS, and receive only the grants required by the above entry points and tenant-scoped repositories. No service-role key or database credential may be exposed to browser code.

## Mandatory verification before migration

1. Run migration tests against PostgreSQL using the exact proposed runtime principal and grants, not the migration owner.
2. Prove tenant A cannot read, update, delete, or infer tenant B Jobs, Events, Stage Effects, Runs, Definitions, or Artifacts, including attempts to forge GUC values or caller-supplied scope arguments.
3. Prove a worker cannot resolve another worker's claim, an expired claim, or a reassigned claim, including attempts to spoof worker IDs.
4. Prove concurrent claimers cannot receive the same queued Job.
5. Prove recovery is bounded, atomic, idempotent under concurrent workers, and preserves checkpoints.
6. Prove event tables reject UPDATE, DELETE and TRUNCATE for the runtime role.
7. Prove Stage Effect replay, lease expiry quarantine, and reconciliation are tenant-bound.
8. Verify existing RouteTool tables and rows remain unchanged.

## Deployment gate

Do not apply migrations, create the runtime role, change the Render start command, or deploy until the trust model, implementation, and all tests above pass. Do not grant BYPASSRLS, trust caller-set GUCs as authentication, or use a superuser connection as a workaround.
