# ADR-051: Durable asynchronous orchestration for spatial jobs

- Status: Accepted for implementation
- Date: 2026-12-13

## Context

Foundry's current HTTP control plane performs some multi-stage network and Gazette workflows synchronously. Route-first orchestration can call a routing provider, acquire source data, archive immutable Artifacts, construct review queues, and validate candidate geometry. These steps have external dependencies, variable latency, and failure modes that should not be coupled to the lifetime of one HTTP request.

Foundry already distinguishes immutable compute Runs from their orchestration context, records Run lifecycle events, and has local filesystem-backed development storage. That local repository is deliberately single-process and is not a distributed job queue. Remote workers execute capabilities; they are not yet durable workflow schedulers.

## Decision

Introduce a durable **Job** control-plane record for asynchronous orchestration. A Job is not a Run:

- A Job represents a user-requested outcome and its orchestration state.
- A Run remains one immutable capability execution attempt with its existing provenance and validation lifecycle.
- A Job may create multiple Runs and immutable Artifacts, and may pause for human review without holding a worker lease.
- Retries create new Run attempts or Job attempts; they never rewrite terminal Run history.

The first production-oriented implementation will use PostgreSQL as the durable job store and queue, rather than introducing Redis/Key Value as a second source of truth.

### Queue and lifecycle contract

1. Create the Job record and its initial queued event in one database transaction. Store an idempotency key scoped to the authenticated tenant/project and operation; a repeated key with the same request returns the existing Job, while a conflicting payload is rejected.
2. Workers claim queued Jobs transactionally using row locking (FOR UPDATE SKIP LOCKED) and a bounded lease. A claim records worker identity, lease expiry, attempt number, and heartbeat timestamp.
3. Workers heartbeat during execution. A lease that expires without a terminal transition makes the Job eligible for recovery; it does not imply that external side effects did not occur.
4. Every orchestration stage must be restart-safe. Persist stage checkpoints and immutable Artifact references before advancing. External provider calls use stable request fingerprints where supported, and any replay must preserve evidence of prior attempts.
5. A Job can transition through queued, running, waiting_for_review, succeeded, failed, or cancelled. Terminal states are immutable. Human review is a durable pause, not a sleeping worker.
6. Cancellation is cooperative. Workers stop before starting another stage, record the outcome, and do not delete already-created Artifacts.
7. Retry creates a new Job attempt or a new Run attempt with explicit lineage. It does not reset a failed record to queued.
8. Job events are append-only and expose stage, timestamps, safe diagnostics, and linked Run/Artifact IDs. Secrets, provider credentials, and raw sensitive request payloads are not copied into event detail.

### HTTP boundary

The trusted application backend will submit a Job and receive 202 Accepted with a stable Job ID and status URL. Separate authenticated reads expose Job state and its event history. The API must enforce tenant/project ownership on submit, read, cancellation, and idempotency-key scope. A service-wide bearer token alone is not sufficient for a public multi-tenant boundary.

The first orchestration target is the Gazette route-first workflow: route candidate -> selective OSM acquisition -> immutable source archive -> reconstruction/review artifacts -> independent validation. The worker must stop at explicit analyst-review gates; it must never approve a route automatically.

### Worker runtime

Use a long-running Render Background Worker only when deployment is authorized and the database-backed queue is implemented. The worker polls PostgreSQL over the private network, claims bounded batches, heartbeats leases, and handles SIGTERM by stopping new claims and finishing or checkpointing its current stage. It does not expose an inbound public endpoint.

Local development keeps a deterministic inline/local runner against the same Job contract. The queue interface must not leak Render-specific details into orchestration logic.

## Consequences

- Slow external calls no longer require an open HTTP request.
- Job state, Run history, Artifact lineage, and human-review pauses remain durable and inspectable.
- PostgreSQL is the authoritative queue and lifecycle store; no additional Redis/Key Value service is required for the first implementation.
- At-least-once execution must be assumed. Idempotency, checkpoints, leases, and immutable evidence are required to prevent duplicate side effects from becoming silent data corruption.
- Job records are separate from Run records and need their own schema, repository, migrations, authorization tests, and retention policy.
- The existing filesystem-backed RunRepository remains a local adapter; it must not be presented as multi-process durable storage.
- A Render worker is an optional deployment target, not part of this decision's implementation or approval.

## Alternatives considered

- Keep long-running workflows synchronous: rejected because provider latency and multi-stage processing make request lifetime unreliable.
- Redis/Key Value queue plus PostgreSQL state: deferred because it introduces two stores and reconciliation complexity before there is a demonstrated throughput need.
- Render Workflows for each stage: deferred because the current workflow needs durable domain state, analyst pauses, and portable local execution; platform workflow orchestration can be reconsidered if scale or fan-out requires it.
- Treat each Job as a Run: rejected because orchestration spans multiple capabilities, source acquisitions, review pauses, and validation stages.
