# Durable Job worker contract

The PostgreSQL Job repository is the durable queue and lifecycle store. The
worker in `execution.job_worker` is a portable orchestration loop; it knows
nothing about Render, HTTP request handlers, or Gazette-specific route rules.

## Operation handlers

Register each supported operation explicitly in `JobOperationRegistry`.
Handlers implement `advance(job, checkpoint, context) -> JobStep` and perform
one bounded stage at a time. A `JobStep` returns:

- a stable stage name;
- a complete replacement checkpoint;
- newly produced Run IDs and immutable Artifact references;
- safe event detail; and
- one outcome: continue, waiting_for_review, or succeeded.

The worker persists the checkpoint and lineage before advancing to another
stage. It yields back to the PostgreSQL queue after a configurable number of
stages, releasing its lease and preserving the checkpoint. A later claim
continues from that checkpoint. A review outcome releases the lease and leaves
the Job in `waiting_for_review`; no worker sleeps while a person reviews data.

## At-least-once and long stages

A worker can crash after an external side effect and before its checkpoint is
committed. Therefore every handler must be restart-safe. Use stable provider
request fingerprints, inspect immutable Artifacts by ID/version/checksum before
repeating publication, and record evidence of distinct provider attempts.
Never assume lease expiry means a stage did not run.

Each `advance` call should be bounded. If a provider call or processing stage
can outlive the lease, it must call `context.heartbeat()` while working. If
the heartbeat fails, stop publishing results and let the expired lease be
recovered. The worker never stores raw exception text in Job events/errors;
it records a safe exception class and a generic diagnostic.

## Lifecycle and remaining integration

- `running -> running` commits a completed stage checkpoint.
- `running -> queued` yields after the per-claim stage budget.
- `running -> waiting_for_review` pauses at a human gate.
- `running -> succeeded` completes the outcome.
- Unhandled operation failures become `failed`; terminal Jobs remain immutable.

The trusted reviewer API must explicitly resume a reviewed Job from
`waiting_for_review` to `queued`. Cancellation, signal handling, periodic
lease recovery, and the Render worker process entrypoint remain separate
integration work. No production operation handler is registered by default:
an unknown operation fails closed rather than executing arbitrary request data.
