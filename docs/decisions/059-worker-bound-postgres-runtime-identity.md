# Decision 059: Worker-bound PostgreSQL runtime identity

- Status: accepted design; implementation pending
- Date: 2026-12-16
- Scope: durable Jobs and stage-effect mutations for the Gazette operator runtime
- Supersedes: no prior decision; refines the staging security boundary in decisions 052, 054, 056, 057 and 058

## Context

The current runtime principal mapping binds a PostgreSQL login to a tenant and project, and the current RLS policies provide read-only tenant/project isolation. This is not sufficient for worker mutations:

- `PostgresJobRepository` directly inserts, updates and selects Jobs and events.
- `PostgresStageEffectLedger` directly inserts and updates stage effects.
- Worker and scope identifiers are passed as ordinary SQL parameters.
- A workload JWT is verified by the HTTP layer, but PostgreSQL does not independently know which worker identity owns the database connection.
- Stage effects are not currently linked to a durable Job or its live worker lease.

A database function that merely accepts tenant, project, worker or job identifiers from the caller would preserve the same trust flaw behind a SECURITY DEFINER boundary. Session GUCs are also caller-controlled and are not identity evidence.

## Decision

Use one dedicated, non-owner PostgreSQL LOGIN principal per deployed worker identity and tenant/project scope. The database maps the authenticated `session_user` to all three values:

- `worker_id`
- `tenant_id`
- `project_id`

The login is provisioned out-of-band and is not shared by distinct worker identities. It is a member of a NOLOGIN, non-superuser, NOBYPASSRLS capability role. The login itself must remain NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION and NOBYPASSRLS. No application or browser receives owner, postgres or service-role database credentials.

The workload JWT remains required at the HTTP boundary. The gateway derives the worker identity from the verified token. All worker database reads and mutations independently derive identity from `session_user`. A token identity that does not match the database login identity must fail closed: the database-visible claimed Job lookup must return no row, and no mutation may succeed.

Database functions are narrowly scoped capabilities, not generic table-write proxies. Each function obtains worker, tenant and project from the protected principal mapping and validates the live Job claim, lease expiry, operation, expected status/stage and relevant idempotency binding. No caller-supplied scope or worker identity is trusted. Direct INSERT/UPDATE/DELETE/TRUNCATE on protected tables remains denied to runtime logins.

### Job operations

The database API must cover only the operations actually needed by the runtime:

1. Claim the next eligible queued Job in the login's tenant/project scope, assigning the mapped worker identity and a bounded lease atomically.
2. Read the currently claimed Job only when its worker, scope, running status and unexpired lease match the database principal.
3. Heartbeat a live claim without permitting lease resurrection.
4. Commit a stage transition/checkpoint/event atomically, validating the expected current status, stage and live lease.
5. Requeue/yield or complete/fail only through the same validated transition capability.
6. Recover expired leases through a separately authorized scheduler/maintenance principal, not an ordinary worker login.

Job creation and analyst review-resume are not worker capabilities. They require separate authenticated application/reviewer paths and must not be smuggled into the worker role.

### Stage-effect operations

Add an explicit durable binding from each stage effect to its parent `job_id` and owning `worker_id`. Enforce a foreign key to the Job and verify that the parent Job is actively claimed by the current database principal before beginning, heartbeating, completing or requiring reconciliation for an effect. The database must also verify that the effect's tenant/project/operation and stage are consistent with the parent Job and permitted transition.

Reconciliation resolution is an analyst/maintenance action and must use a separate trusted principal and audit identity. It is not granted to the worker role.

### RLS and function hardening

- Keep FORCE ROW LEVEL SECURITY on all protected tables.
- Runtime reads are restricted to the principal's tenant/project and, for worker-owned records, its worker claim.
- SECURITY DEFINER functions must be owned by a dedicated NOLOGIN owner, use a fixed safe search_path, schema-qualify objects, revoke EXECUTE from PUBLIC, and grant only exact signatures to the capability role.
- The function owner must not be the runtime login and must not be a superuser. Table ownership and RLS bypass behavior must be explicitly tested; FORCE RLS alone is not treated as proof that a function is safe.
- Events remain append-only.
- Reject caller-controlled identity GUCs and arbitrary tenant/project/worker parameters as authorization inputs.

## Required verification before staging

1. Integration tests connect using a real LOGIN role, not `SET ROLE`.
2. Verify `session_user`, `current_user`, role flags, principal mapping, and actual grants.
3. Verify a worker login cannot directly insert, update, delete or truncate Jobs, events or stage effects.
4. Verify worker A cannot read or mutate worker B's claims, even within the same tenant/project.
5. Verify changing `foundry.tenant_id`, `foundry.project_id` or similar GUCs cannot change scope.
6. Verify a valid JWT for worker B presented over worker A's database login cannot authorize B's claim.
7. Verify claim/heartbeat/transition reject expired leases, stale stages, wrong operation, wrong job, mismatched scope and forged identity arguments.
8. Verify stage-effect creation and all lifecycle operations require a live parent Job claim; verify effects cannot be rebound to another Job.
9. Verify reconciliation cannot be completed by a worker login.
10. Verify transaction rollback leaves no partial Job/event/effect mutation.
11. Exercise the actual psycopg repositories against the restricted login and confirm they use only the approved database capabilities.
12. Run the full CI suite and inspect the final workflow conclusion.

## Consequences

The existing read-only migration is a useful isolation baseline, not a deployable worker runtime. It must not be applied to staging as an intermediate shortcut. The runtime role, migration, repository adapters, API composition and integration tests must be delivered together. Until all required verification passes, keep the staging migration, Render reconfiguration and RouteTool staging connection blocked.
