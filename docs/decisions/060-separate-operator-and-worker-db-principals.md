# Decision 060: Separate operator application and worker database principals

- Status: accepted; application Job creation capability implemented, reviewer/maintenance capabilities pending
- Date: 2026-12-16
- Scope: Gazette operator service database connectivity

## Context

The Gazette operator container hosts multiple trust domains:

- The Jobs HTTP control plane creates and reads Jobs for an authenticated host application principal.
- The worker loop claims and advances Jobs as a machine identity.
- The internal stage gateway verifies a workload JWT and resolves the active Job claim.
- Review/reconciliation operations represent a human or maintenance actor, not a worker.

One shared database connection string cannot safely represent all of these authorities. Granting worker mutation capabilities to the control-plane connection would let an application-facing path act as a worker. Giving the worker login broad Job creation, review, or reconciliation rights would violate least privilege. The current `FOUNDRY_DATABASE_URL` wiring is not yet split by trust domain.

## Decision

The operator runtime must use separate database credentials and connection factories:

1. **Application/control-plane principal** — used only by Jobs HTTP and other authenticated application APIs. It is not a worker identity and cannot claim, heartbeat, transition, or mutate stage effects. Its database scope must be resolved from a trusted application principal. It may create/read Jobs only through narrowly scoped application capabilities.
2. **Worker principal** — a dedicated PostgreSQL LOGIN mapped by protected database metadata to exactly one `worker_id`, tenant and project. It is used only by the worker loop and internal stage gateway. It can claim eligible Jobs and perform lease-bound worker transitions/effect operations. It cannot create arbitrary Jobs, resume reviews, resolve reconciliation, or mutate another worker's records.
3. **Reviewer/maintenance principal** — separate from both above. Review resume and stage-effect reconciliation use a separately authenticated actor and narrowly scoped database functions. These credentials are not made available to the worker process.

Each connection factory is explicit and injected into the component that needs it. No component silently falls back from a missing worker URL to the application URL or vice versa. Startup fails closed if required credentials are missing or if the database-visible principal does not match the configured role identity.

The intended configuration names are:

- `FOUNDRY_DATABASE_URL`: application/control-plane connection only.
- `FOUNDRY_WORKER_DATABASE_URL`: worker connection only.
- Reviewer/maintenance connectivity is not enabled in the initial Gazette worker staging slice unless a separately scoped workflow requires it.

Both database credentials are server-side secrets. Neither is exposed to browsers, public logs, health responses, or API payloads. Runtime logins remain non-owner, non-superuser, non-BYPASSRLS roles.

## Required implementation and verification

- Split the current shared connection factory in the operator composition root.
- Wire `PostgresJobRepository` used by the worker and `WorkerStageAuthorizer` to the worker factory; wire Jobs HTTP to the application repository/factory.
- Replace worker-side direct SQL writes with database capability calls that derive identity from `session_user`.
- Application Job creation uses a separate non-login SECURITY DEFINER owner and a narrowly scoped database function. The function requires an active `application` principal, verifies the requested tenant/project against the protected `session_user` mapping, creates queued Jobs and their initial event atomically, and enforces idempotency. The application login has no direct Job/event DML privileges.
- Ensure the application role cannot invoke worker-only functions and the worker role cannot invoke application create/review functions.
- Add actual-login PostgreSQL tests for both roles and verify the privilege matrix, including same-tenant cross-worker isolation.
- Ensure no environment fallback or shared pool blurs the two principals.
- Verify the deployed process uses the intended principal on each connection by checking `session_user` at startup without returning credentials or sensitive connection details.
- Keep reviewer/reconciliation actions unavailable until their independent principal and audit path are implemented.

## Consequences

The initial staging runtime needs two independently provisioned restricted database logins, not one shared login. This adds configuration but prevents the operator API and worker from inheriting each other's database authority. Until both paths are separated and verified end-to-end, the operator service must not be reconfigured to the staging branch.
