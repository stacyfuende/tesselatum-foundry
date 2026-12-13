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

The current implementation combines `tessellatum_foundry.planning.route_review` and `tessellatum_foundry.planning.place_review` with authenticated synchronous API workflows. Road and place decisions are stored as immutable snapshots with source lineage. Place identity selection and explicit `approve_anchor` are separate decisions; only coordinates recovered from a checksum-verified place-review Artifact can constrain reconstruction. The graph engine supports terminal anchors and intermediate place anchors in Gazette instruction order, with turn-restriction-aware search. Disconnected, out-of-tolerance or pre-first-road anchors fail closed. Candidate geometry remains unapproved.

### Integration boundary

The feature branch now contains authenticated synchronous endpoints for route-scoped OSM acquisition, road and place review queue creation/decisions, direction-specific reconstruction and independent geometry, source-coverage, directed-edge, bus-access-tag and supported turn-restriction validation. The source-backed route workflow can run an ORS candidate, acquire only its OSM way IDs and related restriction members, archive immutable Artifacts and create road review queues. Define asynchronous job contracts for submit, status, review, reconstruction and deliverables as the next orchestration layer. `POST /v1/network/routes` remains a provider-neutral point-to-point routing capability, not the Gazette reconstruction engine. This is not yet a production RouteTool integration or multi-tenant API.

### Output

A generated package contains route metadata, separate outbound/return route geometry, ordered edge/turn schedule, source feature references, Gazette source spans, analyst decisions, acquisition manifests, independent validation report, limitations and human approval record. GeoJSON is a primary spatial output; report/map and other GIS exports are derived artifacts.

## Consequences

This architecture makes the human valuable at the points where judgement is required while automating repetitive technical GIS work. It also creates a reusable product pattern for other route specifications and infrastructure documents.

The routable graph, source-aware road matcher, immutable road/place review snapshots, route-scoped OSM acquisition, constrained candidate reconstruction and independent source-coverage checks are implemented on the feature branch. Asynchronous job orchestration, formatted PDF/report and GIS export generation, authoritative legal bus-access evidence and complete conditional/unsupported turn-restriction coverage, production multi-tenant authorization, RouteTool integration and final human approval remain outstanding. OSM alone cannot establish legal bus access or official route status. The pilot must distinguish generated technical geometry from legally authoritative publication.

## References

- [ADR-047: Live OpenStreetMap and OSINT evidence integration](047-live-osm-and-osint-evidence-integration.md)
- [Nairobi Gazette network input](../guides/nairobi-gazette-network-input.md)
- [Foundry network routing HTTP API](../guides/network-route-http-api.md)
- [Route reconstruction review workflow](../guides/route-reconstruction-review-workflow.md)
