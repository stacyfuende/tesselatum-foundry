# Decision 061: Signed reviewer assertions for database-audited human review

- Status: accepted design; implementation pending
- Date: 2026-12-17
- Scope: human review and review-resume authority for durable Gazette Jobs

## Context

The Jobs API already validates a reviewer credential through the injected `PrincipalResolver`, verifies immutable queue and decision Artifacts, and derives the reviewer subject from the resolved principal. However, the current repository resume method performs direct Job and event DML and accepts a reviewer subject as a method argument. That is not a valid production capability under the restricted application database role, and a database function must not treat an arbitrary subject string or session GUC as proof of human identity.

The application DB login is a service identity shared by requests. PostgreSQL cannot infer which human initiated a request from that shared login.

## Decision

Human review must cross the application/database boundary using a short-lived signed assertion minted only after the trusted API resolver has authenticated and authorized the reviewer.

The assertion is a compact, versioned, HMAC-SHA256-signed claim containing:

- issuer and subject from the validated identity provider principal;
- audience fixed to the Foundry review-resume capability;
- tenant and project from the validated principal;
- Job ID and exact queue/decision Artifact IDs, versions and checksums;
- issued-at and expiry timestamps with a short maximum lifetime.

The browser never supplies the reviewer subject, tenant, project, issuer, or signed assertion. The API derives all claims from the validated principal and the exact Artifact references it has independently verified. It signs only after Artifact lineage, role, checksum and Job checkpoint checks pass.

The database stores the corresponding verification key in a protected security schema. A dedicated non-login reviewer function owner receives only the minimum Job/event/key privileges and scoped RLS policies. A SECURITY DEFINER function verifies the signature, audience, time bounds, tenant/project scope, Job ID, paused review stage and exact queue/decision Artifact references before atomically binding the decision, requeuing the Job and appending an audit event containing the verified issuer and subject.

The reviewer function is callable by the application runtime role but is not callable by the worker identity. The worker cannot create assertions, access the verification key, resume reviews, or write reviewer audit events. The signing key is a server-only secret; it is never returned in API responses, logs, health checks or browser code.

The assertion is short-lived and bound to one Job and one exact evidence pair. A second submission cannot replay it successfully because the first transaction changes the Job out of the waiting state and binds the decision Artifact. Database verification and the state transition occur in one transaction.

## Key provisioning and rotation

Migrations create the restricted key table and function owner but do not invent or generate a production secret. A separate owner-only provisioning operation inserts the same high-entropy key into the protected database verifier table and the application runtime secret store. Rotation supports a key identifier and a bounded overlap period; retired keys are removed after outstanding assertions expire. No secret is committed to Git or placed in a migration.

## Required verification

- Unit tests cover canonical serialization, signature verification, altered claims, wrong audience, wrong scope, wrong Job/evidence pair, expired and not-yet-valid assertions.
- Actual-login PostgreSQL tests prove application reviewers can invoke the capability only with a valid assertion; forged/expired assertions fail; worker logins cannot execute it; direct Job/event DML remains denied.
- Concurrency tests prove two competing review decisions cannot both bind.
- API tests prove the browser cannot submit reviewer identity claims and the resolver's issuer/subject are the only source of audit identity.
- Until the key is provisioned and all tests pass, review resume remains unavailable in staging. The existing endpoint must fail closed when the signer or verifier capability is not configured.

## Consequences

The system records a database-verified human identity without creating one PostgreSQL login per human and without trusting a caller-supplied subject or session GUC. The API remains the identity-provider trust boundary; the database independently verifies that the review assertion was minted by the trusted server and is narrowly bound to one decision.
