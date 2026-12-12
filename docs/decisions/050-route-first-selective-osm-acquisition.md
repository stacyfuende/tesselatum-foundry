# ADR-050: Route-first, selective OpenStreetMap acquisition

- Status: Accepted for implementation
- Date: 2026-12-12

## Context

A Gazette route reconstruction is a route-specific task. Downloading a metropolitan or country-scale OSM road extract before knowing which network features are needed is wasteful and introduces unnecessary storage, transfer, and licensing-management overhead. OpenRouteService already calculates a candidate route from ordered stops and can return OSM way identifiers as route extra information.

## Decision

Use a route-first, selective acquisition strategy:

1. Resolve Gazette instructions into ordered, source-backed waypoints. Unresolved instructions remain unresolved.
2. Ask OpenRouteService for a candidate path through the supplied ordered waypoints. Request OSM way IDs using Directions `extra_info: ["osmid"]`.
3. Preserve the ORS geometry, response metadata, request parameters, and OSM way IDs as provider evidence. The route is a candidate and is not authoritative Gazette geometry.
4. Acquire only the returned OSM way IDs through the Foundry route-scoped Overpass adapter. The query also retrieves restriction relations referencing those ways and all way members of those returned relations; archive the raw response and derived Artifacts with ODbL attribution and acquisition timestamps.
5. Report missing requested route IDs, missing restriction-member ways, and unresolved/incomplete relations separately. Expand to a small, explicitly justified AOI only for unresolved junctions, incomplete relation evidence, disconnected paths, or other evidenced gaps.
6. Never silently replace an ORS candidate with an OSM geometry, infer a missing Gazette stage, or interpret missing OSM tags/relations as proof of access or absence of restrictions.

The route-scoped endpoint accepts at most 500 unique positive way IDs per request. The existing bounded bbox endpoint remains available for targeted local expansion. No city-wide or country-wide extract is the default.

## Consequences

- Individual route reconstruction transfers only a small subset of OSM features rather than a whole metropolitan road network.
- ORS provides efficient candidate path calculation and OSM way references; OSM supplies separately archived source geometry and tags.
- Restriction relations can reference ways outside the selected route-way set. The first response is therefore not a complete network restriction inventory; additional targeted acquisition is required where needed.
- ORS graph freshness and OSM acquisition timestamp may differ. Both are recorded and the mismatch must be considered during validation.
- OSM remains a data source, not legal authority for bus access, service operation, or Gazette conformity.
- ODbL attribution and share-alike obligations must be assessed for derived databases and downstream distribution.

## Implementation boundary

The Foundry ORS adapter requests `osmid` extra information and records deduplicated IDs in route provenance. The authenticated `POST /v1/sources/openstreetmap/route-ways` endpoint performs selective acquisition and immutable archival. It does not call ORS itself and does not auto-approve a route. A future orchestration job may chain routing and source acquisition while preserving the same provenance and review gates.
