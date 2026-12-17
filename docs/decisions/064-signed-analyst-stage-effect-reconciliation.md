# Decision 064: Signed analyst stage-effect reconciliation

- Status: database capability, signer, immutable-evidence verifier, operator API wiring, and regression tests implemented; full CI verification pending
- Date: 2026-12-17
- Scope: resolution of uncertain external provider effects

## Context

A worker can lose its connection after an external provider has performed an operation. The durable stage-effect ledger then records `reconciliation_required`. Re-running the effect may duplicate an external action; allowing an ordinary application login to update the ledger directly would let callers invent successful outcomes and actor identities.

## Decision

Reconciliation is a separate, evidence-bound human capability.

1. A trusted API authenticates a human principal with the explicit `gazette.reconciliation.resolve` action.
2. The API verifies an immutable evidence Artifact in the caller's tenant/project and confirms that it is the required reconciliation-evidence role. The verified evidence, not a browser-supplied result, determines the provider outcome.
3. The API mints a short-lived HMAC assertion binding issuer, subject, tenant, project, exact stage-effect ID, evidence method/reference and immutable Artifact identity/checksum, plus the verified result.
4. The application database login may invoke only the reconciliation SECURITY DEFINER function through the separate `foundry_reconciliation_runtime` capability role. The database verifies signature, audience, actor, scope and time bounds; locks the exact effect; requires `reconciliation_required`; then atomically records the verified result, evidence, actor and audit event.
5. The effect can be resolved only once. Replays, cross-tenant/project assertions, forged signatures and unsupported operations are rejected.
6. Worker, maintenance and ordinary application capabilities do not receive reconciliation function execution or direct stage-effect DML. Membership in the reconciliation capability role is provisioned only for the trusted API database login.

No automatic replay is permitted. A reconciliation decision records an already-observed provider outcome; it does not execute a provider operation.

## Required verification

- Actual PostgreSQL LOGIN tests for valid resolution, audit identity/evidence, replay denial, invalid signature, cross-tenant isolation, and direct-DML denial.
- Worker and maintenance logins cannot invoke the function.
- API/unit tests cover immutable Artifact scope, role, catalog checksum, stored-byte checksum, effect/provider-reference binding, result extraction, and fail-closed missing dependencies. Browser input cannot supply a replacement result.
- The signing secret and matching database verification key are provisioned separately and remain server-side.

## Consequences

The capability remains fail-closed until full CI passes and the matching signing secret, verification key and restricted runtime membership are provisioned. No signing key, runtime membership, staging migration, or production configuration is provisioned by this migration.
