# ADR-049: Conversational spatial operations with professional defaults

- Status: Accepted for implementation on the Gazette reconstruction feature branch
- Date: 2026-12-12
- Scope: Conversational invocation of reusable Foundry spatial capabilities

## Context

A user should be able to request a standard spatial operation in ordinary language (for example, "buffer these features by 500 metres") without manually configuring a GIS processing chain. Foundry already has versioned vector.buffer and vector.reproject contracts, isolated implementations, Run/Artifact lifecycle and Recipe composition. The missing layer is intent-to-capability planning and an authenticated application/tool interface.

## Decision

Add a planning layer that maps clear spatial intents to exact registered capabilities, applies safe professional defaults, exposes assumptions and requests human input only when a material ambiguity or consequence requires it.

For a local buffer over geographic input whose full extent fits one WGS84 UTM zone, the default plan is reproject to that UTM CRS, buffer in the requested ground unit, then reproject to the input CRS. For already projected inputs, retain the input CRS and convert requested units to its native horizontal axis unit. Use existing vector.buffer defaults unless the user specifies otherwise.

The initial implementation is `tessellatum_foundry.planning.spatial_operations.plan_vector_buffer`. It creates a deterministic plan and explicitly returns `planned_not_executed`; actual computation must pass through registered Foundry Cells/Runs and output validation.

## Professional judgement policy

Routine, reversible, well-specified operations may use documented defaults without an extra confirmation prompt. The plan must expose selected CRS, units, method and assumptions. Ask for input or human review when the extent spans multiple UTM zones, is polar/large-area, CRS metadata is missing/uncertain, units are ambiguous, or the result has legal, safety, engineering or policy consequences. A computationally valid output is not automatically suitable for a particular decision.

## Product and integration boundary

RouteTool and other Tessellatum clients own conversational/UI experience, user identity, permissions, quotas and approvals. Foundry owns capability discovery, intent planning, execution, validation, provenance and immutable outputs. A ChatGPT integration must call a secured server-side Foundry tool/API; it must not expose service tokens or worker/provider credentials in the browser. The local planner is not itself a ChatGPT connector or public API.

## Consequences and next work

The next implementation stages are a generic operation planner, artifact inspection, a secured asynchronous spatial-operation API/tool surface, and end-to-end execution returning map-ready output Artifact references plus validation/provenance. Expand beyond buffer/reproject only as capabilities have contracts, implementations and tests. Avoid unbounded natural-language-to-code execution: conversational requests resolve only to registered capabilities and explicit parameters.
