# ADR-045: Provider-neutral network routing capability

**Status:** Accepted; initial provider adapter and Run integration implemented on feature branch, full repository CI passed (232 tests)  
**Date:** 2026-12-11

## Context

Tessellatum products need reusable network routing without coupling each product to a particular routing vendor. RouteTool already has a routing API integration, but product-specific API behavior is not a suitable shared contract. Foundry separates a Capability's semantics from the implementations that realize it and requires exact-version conformance before dispatch.

Routing is materially different from deterministic local vector operations: outputs depend on provider network data, coverage, profile mapping, traffic or other provider conditions, and provider availability. A provider response is not interchangeable merely because it contains a line and a distance.

## Decision

Introduce the engine- and provider-neutral `network.route@1.0.0` contract.

The first version accepts an ordered WGS84 point collection with stable stop identifiers and supports the neutral travel profiles `car`, `bicycle`, and `pedestrian`; objectives `fastest` and `shortest`; optional round trips; and optional hard maximum distance/duration constraints.

It exposes two outputs:
- `route`: network-derived WGS84 route geometry.
- `legs`: a `NetworkRouteLegCollection` JSON object containing ordered records with zero-based sequence, stable from/to stop identifiers, distance in metres, and duration in seconds.

The contract is explicitly `nondeterministic` and sets `cache_policy` to `disabled` for v1. Implementations must record provider identity, profile mapping, and relevant request/data attribution in immutable Run provenance. Unsupported objectives or constraints must fail closed. Partial routes, omitted stops, fabricated straight-line geometry, and silent profile substitution are not successful outputs.

Implementations remain separate versioned manifests. A provider adapter is eligible for execution only after passing the exact capability-version conformance suite. Provider selection and credentials belong to implementation configuration and secret management, not user-authored Geo-Cell parameters.

## Conformance boundary

The shared suite must test:
- stop identity, order, and round-trip closure;
- geometry presence, CRS, and network-derived output;
- exact leg cardinality and stop references;
- distance/duration units, finiteness, and route-total reconciliation;
- unsupported profiles/objectives/constraints;
- unreachable stops, partial responses, snapping failures, provider errors, and timeouts;
- provenance completeness and absence of silent provider substitution.

Provider-specific tolerances and limitations must be declared by each implementation and reviewed before it can be treated as conformant. The independent output critic checks WGS84 CRS, valid route geometry, ordered stop occurrence along the route, MultiLineString part continuity, stop endpoint correspondence within an explicit tolerance, exact ordered leg cardinality and stop references, finite non-negative metric values, and supplied hard limits. Network provenance itself must be established by the implementation and immutable Run evidence; geometry alone cannot prove that a line follows a routable network. A passing contract-schema test alone is not implementation conformance.

## Consequences

Foundry can expose a stable routing operation to RouteTool and future products while retaining provider choice behind the implementation boundary. RouteTool remains responsible for its user experience, planning workflows, saved plans, and commercial rules.

The initial OpenRouteService adapter is registered separately from the contract and wired to the Run/Artifact/Validation Report lifecycle on the feature branch. It emits separate route-geometry and leg-metric Artifacts, records provider attribution in Run events and Artifact metadata, and can participate in Recipes. Its tests use injected provider responses; they do not establish live provider availability, geographic coverage, legal data rights, or production readiness. No live provider request or production traffic is authorized by this ADR.

## Alternatives considered

- **Embed OpenRouteService semantics in the Capability:** rejected because it couples the shared contract to one vendor and its profile vocabulary.
- **Treat any provider response as equivalent:** rejected because profile mapping, stop order, coverage, constraints, and metric semantics differ.
- **Cache route results by default:** rejected for v1 because external network data and provider conditions can change without a stable snapshot identifier.
- **Let each product own its own provider integration:** rejected as the long-term architecture because it duplicates provider adapters and validation across products.
