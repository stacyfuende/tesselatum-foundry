# ADR-061: Database-authenticated worker mutation capabilities

- Status: proposed implementation contract
- Date: 2026-12-16
- Scope: durable Gazette reconstruction Jobs and stage effects

## Decision

Worker mutation authority is established by the PostgreSQL login mapped in the protected `foundry_security.runtime_principals` table. Worker-supplied tenant, project, worker, operation, or principal identifiers are not authorization evidence.

The worker application connects through its dedicated worker database URL. It invokes narrowly scoped PostgreSQL functions; it does not receive direct table mutation grants. Each function is owned by a dedicated `NOLOGIN`, non-superuser, non-`BYPASSRLS` role. Function execution is granted only to the restricted runtime role. Function owners retain only the table privileges and RLS policies required by their specific capability.

## Implemented capability slice

- Claim: `foundry_claim_gazette_job` selects only queued `gazette.route.reconstruct` Jobs in the login-mapped tenant/project and assigns the mapped worker.
- Heartbeat: `foundry_heartbeat_gazette_job` extends only an unexpired claim owned by the mapped worker.
- Transition: `foundry_transition_gazette_job` advances only a live claim owned by the mapped worker; it records the event atomically and releases the lease when the Job leaves active execution.
- Stage-effect begin: `foundry_begin_gazette_stage_effect` binds a new or replayed effect to the mapped worker, exact parent Job, operation, stage, idempotency key, and request. It supports only two explicit namespaces: the worker-to-gateway intent and the gateway's internal stage execution. Expired uncertain effects are quarantined, never blindly replayed.
- Stage-effect heartbeat: `foundry_heartbeat_gazette_stage_effect` extends only a live effect lease under a live parent Job claim.
- Stage-effect completion: `foundry_complete_gazette_stage_effect` commits a result only while both the effect lease and parent Job claim remain live.
- Stage-effect quarantine: `foundry_quarantine_gazette_stage_effect` records uncertain provider outcomes without allowing the worker to resolve them.

The stage-effect operation allowlist permits only `gazette.route.reconstruct` and `gazette.route.reconstruct.gateway`; both must reference a live parent Job whose operation is `gazette.route.reconstruct`. The transition capability permits only the worker lifecycle targets `running`, `queued`, `waiting_for_review`, `succeeded`, `failed`, and `cancelled`. Analyst review decisions and lease recovery remain separate capabilities and are not exposed to workers.

## Required properties

- Derive identity from `session_user` through protected database metadata.
- Ignore caller-controlled session GUCs as identity evidence.
- Validate tenant, project, operation, worker, current status, and live lease in the database.
- Use a fixed safe `search_path`, schema-qualified security helpers, no PUBLIC function execution, and restricted function ownership.
- Keep worker direct INSERT/UPDATE/DELETE privileges on protected tables absent.
- Exercise each capability through a real restricted LOGIN connection, not `SET ROLE`.
- Test cross-tenant, cross-worker, wrong-operation, expired-lease, forged-scope, and direct-DML rejection.

## Remaining work

Active-claim lookup, application Job creation/read/review, and maintenance/reconciliation still require separate capabilities and actual-login tests. Analyst reconciliation remains deliberately unavailable to the worker login. No staging migration or service reconfiguration is authorized until the complete set passes CI and security tests.
