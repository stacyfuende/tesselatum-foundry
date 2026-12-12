# ADR-048: Human-in-the-loop Gazette-to-network reconstruction

- Status: Accepted for implementation on the Gazette reconstruction feature branch
- Date: 2026-12-12
- Decision owners: Tessellatum Foundry / RouteTool
- Scope: Route specification interpretation, source-network reconstruction, analyst review and report generation

## Context

The Gazette pilot is not primarily a dataset comparison exercise. Its intended output is a generated, GIS-ready representation and technical report of the routes described in an official route schedule. A user should not have to manually draw every road segment in RouteTool. Foundry should perform the source acquisition, feature matching, graph construction, path reconstruction, validation and report preparation, with a human resolving ambiguity and approving the deliverable.

RouteTool is the natural user-facing workspace; Foundry is the reusable spatial computation and evidence engine. A point-to-point routing API alone cannot meet this requirement: a Gazette route contains ordered road instructions, named places, turns, restrictions and potentially incomplete text. Reconstructing it requires a source network graph and instruction-to-network matching.

## Decision

Adopt a human-in-the-loop **Gazette-to-Network Reconstruction** workflow.

### Responsibilities

- RouteTool owns user/project experience, document upload, authentication, review map, analyst decisions, approvals and exports.
- Foundry owns document interpretation contracts, source acquisition, evidence lineage, candidate matching, graph/path reconstruction, route geometry, validation and generated artifacts.
- The analyst resolves uncertain road/place identity, incomplete instructions, conflicting evidence and route suitability, and explicitly approves the finished report.

The integration is server-to-server. RouteTool must not expose Foundry service credentials or routing-provider keys to browser clients. RouteTool remains responsible for user identity and entitlements. The current Foundry single-service-token API remains a trusted prototype boundary, not a production multi-tenant API.

### Workflow

1. Preserve the source document and exact page/column spans.
2. Parse each route and direction into ordered, source-linked instructions.
3. Acquire a temporally appropriate source network (current OSM for present-day reconstruction; dated source data for historical state) and supplementary open/authoritative sources where useful.
4. Match instructions and landmarks to candidate source features; build a routable graph preserving IDs, direction, restrictions, access evidence, grade separation and provenance.
5. Present candidates and reasons in RouteTool for explicit analyst decisions.
6. Reconstruct direction-specific ordered edges and geometry from reviewed instructions and network constraints.
7. Independently validate connectivity, sequence coverage, direction, turn restrictions, access evidence, geometry and completeness.
8. Generate the technical route report, map and GIS exports with provenance and limitations.
9. Require explicit human approval before publishing.

### Human review contract

A review queue is ordered and direction-specific. Every instruction retains original text and candidate source IDs. Decisions are attributable (reviewer, timestamp, rationale) and may select, reject or request more evidence. One candidate may be selected per instruction. A selected candidate is not proof of network connectivity or legal access. Missing return instructions are never inferred by reversing the outbound direction.

The initial review-queue implementation is `tessellatum_foundry.planning.route_review`; it builds queues, records explicit decisions and computes instruction-selection readiness. It does not yet persist decisions to the evidence store or generate route geometry.

### Integration boundary

Define asynchronous reconstruction job contracts for submit, status, review queue, analyst decisions, reconstruction, and deliverables. The existing `POST /v1/network/routes` remains a provider-neutral point-to-point routing capability and must not be presented as the Gazette reconstruction engine. The full API is a subsequent implementation stage.

### Output

A generated package contains route metadata, separate outbound/return route geometry, ordered edge/turn schedule, source feature references, Gazette source spans, analyst decisions, acquisition manifests, independent validation report, limitations and human approval record. GeoJSON is a primary spatial output; report/map and other GIS exports are derived artifacts.

## Consequences

This architecture makes the human valuable at the points where judgement is required while automating repetitive technical GIS work. It also creates a reusable product pattern for other route specifications and infrastructure documents.

The implementation requires a routable graph model, source-aware instruction matcher, constrained path reconstruction, durable job/review state, and report generator. These are not yet complete. OSM alone cannot establish legal bus access or official route status. The pilot must distinguish generated technical geometry from legally authoritative publication.

## References

- [ADR-047: Live OpenStreetMap and OSINT evidence integration](047-live-osm-and-osint-evidence-integration.md)
- [Nairobi Gazette network input](../guides/nairobi-gazette-network-input.md)
- [Foundry network routing HTTP API](../guides/network-route-http-api.md)
- [Route reconstruction review workflow](../guides/route-reconstruction-review-workflow.md)
