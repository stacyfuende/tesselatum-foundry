# Decision 063: Maintenance quarantine for expired worker leases

- Status: accepted; implementation added, full CI verification pending
- Date: 2026-12-17
- Scope: safe recovery of abandoned Gazette reconstruction Jobs

## Context

A worker can disappear after claiming a durable Job or while an external stage effect is in progress. Treating an expired lease as permission to replay work is unsafe: an external provider may have completed an effect even though Foundry did not record its result. Replaying it blindly can duplicate external actions or create inconsistent provenance.

Maintenance is not a worker and is not a human reviewer. It must not inherit either authority.

## Decision

A dedicated PostgreSQL capability is provided by `foundry_maintenance_runtime`, with a separate non-login function owner and a protected runtime-principal mapping. The maintenance function derives tenant, project and principal type from `session_user`; it accepts only a bounded batch size, never a caller-supplied tenant, project, worker ID or Job ID.

For each expired running Gazette reconstruction Job in the mapped tenant/project, the function performs one atomic transaction:

1. Locks the expired Job with `FOR UPDATE SKIP LOCKED`.
2. Changes every `in_progress` stage effect belonging to that Job into `reconciliation_required`, even if its individual effect lease has not elapsed. Once the parent worker lease expires, that worker can no longer validly complete or heartbeat the effect; retaining it as active would misrepresent execution authority. Execution tokens and leases are cleared.
3. Marks the Job failed with the `expired_worker_lease` error, clears worker and lease fields, and records how many effects were quarantined.
4. Appends an immutable `job_lease_expired_quarantined` event with the prior worker identity and explicit `no_automatic_replay` policy.

It does not requeue Jobs, retry provider operations, execute stages, alter succeeded effects, decide human review, or resolve reconciliation. A Job with no expired in-progress effects is still failed rather than automatically replayed. This is deliberately conservative until an explicit retry policy can prove replay safety.

## Privilege boundary

- `foundry_maintenance_runtime` is a NOLOGIN capability role; a future dedicated restricted LOGIN must be explicitly mapped as `principal_type = maintenance` and granted membership.
- The maintenance function owner has only scoped Job/effect/event privileges and RLS policies.
- Application, worker and reviewer logins are not members and cannot execute the function.
- The maintenance login receives no direct table DML privileges.
- No maintenance secret, LOGIN principal, or membership is provisioned by this migration.
- Batch size is constrained to 1–100; concurrent maintenance callers partition work through row locking and `SKIP LOCKED`.

## Verification required

Actual-login PostgreSQL tests must prove:
- the maintenance login can quarantine only expired Jobs in its mapped tenant/project;
- all in-progress effects belonging to an expired parent Job become `reconciliation_required`, including effects whose own lease has not elapsed;
- succeeded effects and unexpired Jobs remain untouched;
- repeated invocation is idempotent;
- worker and application logins cannot execute the function;
- the maintenance login cannot directly mutate Job or effect tables.

The full PostGIS CI suite must pass before any staging migration or runtime credential provisioning.
