# ADR-047: Durable Run orchestration and provider-neutral compute adapters

**Status:** Proposed  
**Date:** 2026-12-18

## Context

The current local SDK supports sequential Recipe execution. An initial remote worker transport exists. The owner application also has a short-lived Vercel Sandbox route-analysis path. These are useful execution proofs but do not provide a durable hosted service for long-running spatial workloads.

## Decision proposed

Separate Run orchestration from the worker provider.

The control plane MUST persist a Run before dispatch and return its Run ID for non-trivial work. A durable queue or equivalent delivery mechanism dispatches work to a provider-neutral Compute Adapter. Worker delivery is assumed to be at least once; workers must be idempotent for a specific Run/node/attempt identity.

Adapters declare supported runtimes, implementations, regions, resource limits, network policy, concurrency, persistence and cost characteristics. The orchestrator selects only an implementation that exactly satisfies the pinned requirements.

Initial adapters:
- local Docker worker (existing foundation);
- authenticated remote HTTP worker (existing, hardening incomplete);
- Vercel Sandbox for bounded isolated execution (existing application experiment);
- additional container/batch providers only when workload requirements justify them.

The HTTP control API must not remain open while a long-running geospatial computation executes. It accepts the request, persists the Run, dispatches the work and returns the Run ID. Clients inspect events/status separately.

## Consequences

- Run status transitions, leases, retries, cancellation, queue delivery, orphan cleanup and event ordering require explicit tests.
- A retry creates a new Run attempt and preserves the prior terminal attempt.
- No worker receives broad control-plane credentials.
- Network access is deny-by-default and allowlisted only per declared policy.
- Runtime/provider selection is recorded in immutable Run provenance.
- The platform must remain operable in local mode without a paid hosted queue.

## Alternatives considered

- Synchronous serverless request for all workloads: rejected because request lifetimes and resource limits are unsuitable for long spatial jobs.
- Vercel Sandbox as the only runtime: rejected because it couples the product to one provider and one pricing/plan model.
- Arbitrary shell or user-code execution in shared workers: rejected on security grounds.
