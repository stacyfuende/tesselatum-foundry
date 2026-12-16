# Durable Job queue tenant isolation remediation

Status: design checkpoint; not approved for deployment.

## Findings

The current `PostgresJobRepository` uses tenant/project predicates for owner-facing reads and updates, but PostgreSQL does not enforce those predicates as a security boundary. Migrations 0001-0004 create Jobs, Job Events, and Stage Effects without RLS. Migrations 0005-0006 protect Runs and Definitions only.

The worker has two distinct access patterns:

1. Queue coordination: claim queued work, recover expired leases, and resolve a live claim to its authoritative tenant/project scope.
2. Tenant operations: read and mutate a specific Job, append/read its events, and manage stage-effect idempotency.

These must not share broad table privileges.

## Trust model decision for the current single-tenant staging pilot

The staging pilot must not pretend that a caller-set tenant GUC is authentication. For this deployment, use a **database principal permanently bound to one tenant/project**:

- Create a dedicated non-login group role for the exact staging tenant/project and a dedicated login role for the Gazette runtime.
- Store the tenant/project binding in a protected database mapping keyed by `session_user` (not `current_user`, because SECURITY DEFINER changes current_user). The runtime login must not own or modify the mapping table, and must not be a member of any other tenant role.
- RLS policies derive tenant/project exclusively from that protected mapping. GUC values may be set transaction-locally for query ergonomics, but policies must compare them to the protected mapping and reject mismatches.
- Do not grant the runtime login membership in the migration owner, postgres, service_role, or any role with BYPASSRLS. Do not allow it to SET ROLE into another tenant principal.
- Queue claim/recovery must not bypass this tenant boundary. The staging worker claims only within its fixed tenant/project. If a later deployment requires a genuinely shared cross-tenant queue, it needs a separate broker principal and a narrowly audited claim protocol; do not expand this pilot role.
- Worker authentication remains separate from tenant identity. The database must validate a worker credential against a protected worker registry and bind every claim to the authenticated worker principal. A caller-supplied worker_id is not proof of identity.

This is intentionally a single-tenant pilot architecture, not a claim that one shared runtime login is safe for arbitrary tenants. A future multi-tenant service must use distinct database principals per tenant or a separately designed cryptographically authenticated scope assertion.

## Required implementation

- Enable and FORCE RLS on `foundry_jobs`, `foundry_job_events`, and `foundry_stage_effects`.
- Add protected tenant/project and worker-principal registries. Only the migration owner may modify them.
- RLS policies derive scope from `session_user` and the protected principal mapping; any GUC must match that mapping.
- Owner-facing operations retain explicit tenant/project predicates and establish transaction-local scope.
- Queue claim/recovery operations are tenant-bounded for this pilot. Claim results are minimal and claim resolution checks the authenticated worker, job, and live lease.
- Lease recovery is bounded and atomic, preserves checkpoints, increments attempts, clears lease ownership, and appends an immutable event.
- Stage-effect heartbeat, completion, and reconciliation are tenant/project bound and validate the active worker/job claim as well as execution token and lease.
- Runtime login is non-superuser, NOBYPASSRLS, non-owner, and receives only necessary table/function grants. No service-role key or database credential is exposed to browser code.

## Mandatory verification before migration

1. Run migration tests against PostgreSQL using the exact proposed runtime login and grants, not the migration owner.
2. Prove the staging principal cannot read, update, delete, or infer another tenant's Jobs, Events, Stage Effects, Runs, Definitions, or Artifacts.
3. Prove setting arbitrary `foundry.tenant_id` / `foundry.project_id` GUC values cannot change the principal's protected scope.
4. Prove a worker cannot spoof another worker ID, resolve another worker's claim, use an expired claim, or use a reassigned claim.
5. Prove concurrent claimers cannot receive the same queued Job.
6. Prove recovery is bounded, atomic, idempotent under concurrent workers, and preserves checkpoints.
7. Prove event tables reject UPDATE, DELETE and TRUNCATE for the runtime role.
8. Prove Stage Effect replay, lease expiry quarantine, and reconciliation are tenant-bound.
9. Verify existing RouteTool tables and rows remain unchanged.

## Deployment gate

Do not apply migrations, create the runtime role, change the Render start command, or deploy until the principal binding, worker authentication, implementation, and all tests above pass. Do not grant BYPASSRLS, trust caller-set GUCs as authentication, or use a superuser connection as a workaround.
