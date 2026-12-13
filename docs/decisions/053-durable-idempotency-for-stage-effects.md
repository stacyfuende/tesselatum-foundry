# ADR-053: Durable idempotency for external workflow stage effects

- Status: Accepted for implementation
- Date: 2026-12-13

## Context

The PostgreSQL Job repository makes Job creation idempotent, but it does not make a stage's external effects idempotent. A worker can successfully call the route API, cause a provider request, create immutable Artifacts, and then lose its lease before committing the Job checkpoint. The next worker must assume the effect may already have happened.

The current Gazette HTTP stage driver calls synchronous network-route API endpoints. Those endpoints create a new stop Artifact and execute a new Run on each request. OSM acquisition creates a fresh acquisition identity and archives immutable Artifacts. Review-queue creation and reconstruction also publish Artifacts. Sending an Idempotency-Key header from the worker alone would not solve this: the receiving service must durably enforce it.

## Decision

Implement a durable idempotency ledger at the receiving Foundry service boundary before enabling automatic retries of non-idempotent Gazette stages.

1. Scope each key by tenant, project, operation, and stage. Derive a stable key from Job ID, stage name, and canonical input fingerprint.
2. Persist key, canonical request checksum, state, and result reference transactionally. Same-key/same-checksum replay returns the original result; same-key/different-checksum is a conflict.
3. Represent in-progress work explicitly. Concurrent requests with the same key must not execute the provider or publish Artifacts twice.
4. Persist a recoverable attempt before invoking an external provider. If the provider lacks idempotency, retain each provider attempt and reconcile discoverable output before retry.
5. Publish immutable Artifacts with deterministic IDs derived from idempotency scope and output role. Verify existing IDs and checksums; never overwrite.
6. Store the completed response or stable result reference before acknowledging success.
7. Use PostgreSQL as the authoritative ledger alongside Jobs. The filesystem Artifact store is not a distributed idempotency ledger.
8. Enforce trusted tenant/project scope at the service boundary; never trust browser-supplied scope.

## Retry semantics

- Completed replay returns the same Artifact references and does not start a new Run or acquisition.
- Expired in-progress work is reconciled before retry. Reuse provider idempotency keys where supported; otherwise record a distinct provider attempt and reconcile before another call.
- Checksum mismatch is a hard conflict.
- Unreconcilable effects fail closed for operator intervention; they are not silently repeated.

## Consequences

Job-level idempotency and stage-effect idempotency are separate guarantees. Stable worker fingerprints are necessary but insufficient without receiver-side enforcement. The route API needs a PostgreSQL-backed stage ledger and trusted scope injection before Gazette Jobs are production-safe. Existing synchronous endpoints are not replay-safe until the ledger is implemented and tested. No live migration, deployment, or external acquisition is authorized.

## Alternatives considered

- Header only: rejected because a header without durable receiver-side enforcement provides no guarantee.
- Job checkpoints as ledger: rejected because an external effect can succeed before the checkpoint commits.
- Immutable Artifact writes alone: rejected because provider calls and Run creation can repeat, and writes do not coordinate concurrent requests.
