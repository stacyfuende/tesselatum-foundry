# Durable Job worker contract

The PostgreSQL Job repository is the durable queue and lifecycle store. The worker in execution.job_worker is a portable orchestration loop; it knows nothing about Render, HTTP request handlers, or Gazette-specific route rules.

## Operation handlers

Register each supported operation explicitly in JobOperationRegistry. Handlers implement advance(job, checkpoint, context) -> JobStep and perform one bounded stage at a time. A JobStep returns a stable stage name, a complete replacement checkpoint, newly produced Run IDs and immutable Artifact references, safe event detail, and one outcome: continue, waiting_for_review, or succeeded.

The worker persists the checkpoint and lineage before advancing to another stage. It yields back to PostgreSQL after a configurable number of stages. A review outcome releases the lease and leaves the Job waiting_for_review; no worker sleeps while a person reviews data.

## At-least-once and long stages

A worker can crash after an external side effect and before its checkpoint is committed. Every handler must therefore be restart-safe. Use stable provider request fingerprints, inspect immutable Artifacts by ID/version/checksum before repeating publication, and record evidence of distinct provider attempts. Never assume lease expiry means a stage did not run.

**Current limitation:** the Gazette HTTP driver calls synchronous route API endpoints that do not yet enforce a durable receiver-side idempotency ledger. The Jobs API Idempotency-Key protects Job creation only; it does not protect downstream route, OSM, review, or reconstruction effects. Do not enable automatic live retries/recovery of these Gazette stages until ADR-053 is implemented. A header alone is not an idempotency guarantee.

See [ADR-053](../decisions/053-durable-idempotency-for-stage-effects.md). The receiving service must durably bind a scoped key to a canonical request checksum and completed result, reject conflicting replays, and reconcile expired in-progress effects.

Each advance call should be bounded. Long stages must heartbeat. If heartbeat fails, stop publishing results and let lease recovery take over. Job events must not contain raw provider exception text.

## Lifecycle and remaining integration

- running -> running commits a completed stage checkpoint.
- running -> queued yields after the per-claim stage budget.
- running -> waiting_for_review pauses at a human gate.
- running -> succeeded completes the outcome.
- Unhandled operation failures become failed; terminal Jobs remain immutable.

The trusted reviewer API resumes a reviewed Job. Cancellation, signal handling, periodic lease recovery, and the Render worker process entrypoint remain separate integration work. No production operation handler is registered by default: unknown operations fail closed.
