# Decision 060: Separate operator application and worker database principals

- Status: accepted; worker, application Job creation/read, signed reviewer, expired-lease quarantine, and analyst reconciliation capabilities implemented in code and full CI verified; staging login/key provisioning and controlled deployment verification remain pending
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
3. **Reviewer principal** — the API authenticates the human reviewer, then mints a short-lived signed assertion. A separate `foundry_reviewer_runtime` database role gates the reviewer function; the application login is a member only when reviewer signing is configured. The worker is not a member and cannot execute the function. The signing secret and matching database verification key are provisioned separately and remain server-side.
4. **Maintenance principal** — a separate `foundry_maintenance_runtime` role invokes one narrowly scoped capability using a protected `session_user` mapping with `principal_type = maintenance`. It can quarantine expired Gazette worker leases and their expired in-progress effects. It cannot create Jobs, execute stages, requeue Jobs, resume reviews, or resolve analyst reconciliation. The worker, application, and reviewer logins are not members.
5. **Analyst reconciliation** — a separate signed capability binds the authenticated human issuer/subject, tenant/project, exact effect, immutable evidence Artifact and verified provider result. The API must derive the result through a trusted evidence verifier before minting the assertion. A separate `foundry_reconciliation_runtime` role gates the database function; worker and maintenance logins cannot invoke it. The API evidence verifier, signed assertion composition, operator runtime wiring and regression tests are implemented; full CI verification remains pending.

Each connection factory is explicit and injected into the component that needs it. No component silently falls back from a missing worker URL to the application URL or vice versa. Startup fails closed if required credentials are missing or if the database-visible principal does not match the configured role identity.

The intended configuration names are:

- `FOUNDRY_DATABASE_URL`: application/control-plane connection only.
- `FOUNDRY_WORKER_DATABASE_URL`: worker connection only.
- `foundry_reviewer_runtime` is a separate `NOLOGIN` capability role; membership is limited to the authenticated application DB login when the signed-reviewer feature is configured. The signing secret and matching database key are not created by migrations.
- `foundry_maintenance_runtime` is a separate `NOLOGIN` capability role; its dedicated login mapping and role membership must be provisioned independently. The maintenance function never requeues or replays work; it quarantines every in-progress effect attached to an expired parent Job (even if the effect's own lease has not elapsed) and fails the Job for human follow-up.
- Analyst reconciliation remains disabled until full CI passes and the matching server-side signer secret, database verification key, and restricted application-login membership are provisioned.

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
- Signed reviewer resume is fail-closed when the signer/key or reviewer role membership is absent. The DB verifies the signed issuer, subject, audience, scope, time bounds and exact Artifact references before the atomic Job transition and audit event.
- Maintenance quarantine is implemented as a separate `SECURITY DEFINER` capability with actual-login integration tests; it must not be scheduled or provisioned until the full CI suite passes.
- Analyst reconciliation uses a separate HMAC key table and SECURITY DEFINER function; the DB verifies the signed scope and only transitions a matching `reconciliation_required` effect once. The API derives result data from an immutable evidence Artifact rather than accepting browser-supplied outcomes. Actual-login and API regression tests are implemented; full CI and separate key/role provisioning remain required before enabling it.

## Consequences

The initial staging runtime needs two independently provisioned restricted database logins, not one shared login. This adds configuration but prevents the operator API and worker from inheriting each other's database authority. Until both paths are separated and verified end-to-end, the operator service must not be reconfigured to the staging branch.
