# Route reconstruction review workflow

Foundry generates candidate route interpretations and network geometry; the analyst reviews ambiguous source matches and approves the resulting route deliverable. RouteTool is the human-facing workspace. It must not duplicate Foundry's spatial computation or expose Foundry/provider credentials to the browser.

## Product boundary

- **RouteTool:** project creation, document upload, user identity, review UI, map interaction, analyst decisions, approvals, exports and customer-facing workflow.
- **Foundry:** source acquisition, parsing/reconstruction computations, network matching, graph construction, turn/access constraint evaluation, route geometry, validation, provenance and reproducible artifacts.
- **Human reviewer:** resolves ambiguous identity, incomplete instructions, source conflicts and suitability questions; accepts or rejects the generated route output.

The integration is server-to-server. RouteTool authenticates its user, enforces entitlements and forwards a scoped job to Foundry. Foundry receives a service identity and a workflow/job identifier, never a browser-held secret. The current single-service-token API is a trusted prototype boundary, not yet a multi-tenant production interface.

## Intended user journey

1. **Create a route reconstruction project.** Upload a Gazette, route schedule, planning document or structured instructions. Preserve the original file and page/column references.
2. **Interpret the specification.** Extract route, direction, ordered instructions, origin/destination, named places, explicit restrictions and source passages. Outbound and return are separate specifications. Never derive one by reversing the other.
3. **Acquire source networks.** Select a current or historically appropriate OSM snapshot and any additional licensed/open authoritative datasets. Preserve query/AOI, timestamps, licence, raw bytes, checksums and coverage gaps.
4. **Generate candidates.** Match road names and landmarks, build a routable graph from source features, and propose ordered network paths. Candidate generation may use exact aliases, spatial context, topology, turn restrictions and explicit route constraints. Each decision records its method and input versions. A single name match is not sufficient proof of identity.
5. **Present a review queue.** RouteTool displays each Gazette instruction beside its source text, candidate roads, map context, supporting evidence, ambiguity and reason. The analyst can select a candidate, reject it, or request more evidence. Decisions include reviewer, timestamp and rationale.
6. **Reconstruct geometry.** Only selected anchors/instructions are passed to the network reconstruction engine. Generate direction-specific ordered edge sequences and geometry; preserve segment IDs, source IDs, orientation, junctions and turn decisions.
7. **Validate independently.** Check graph continuity, endpoint gaps, direction, turn restrictions, access evidence, route coverage against the instruction sequence, geometry validity and source coverage. Unknown access is reported as unknown, not permission. Validation does not certify legal status.
8. **Approve and generate deliverables.** Human approval is a distinct gate after computation and validation. Generate GeoJSON, GIS-ready layers, route schedule/report, map outputs and a provenance/limitations appendix. Keep every generated version linked to its source documents, acquisitions, decisions and Foundry Runs.

## Workflow states

The project-level workflow is:

`draft → specification_ready → sources_ready → candidates_ready → review_required → reconstruction_ready → reconstructed → validation_required → validated → awaiting_approval → approved → published`

A job may instead be `blocked`, `needs_more_evidence` or `rejected`. A transition requires evidence for the preceding gate. Do not advance merely because a computation returned HTTP 200.

Candidate-level road review decisions are `pending`, `select`, `reject` and `needs_more_evidence`. Selection is exclusive per instruction. Place identity review is separate: an analyst must `select` a gazetteer candidate and then explicitly `approve_anchor` before its coordinates can constrain geometry. A selected or approved candidate is not a validated or approved route.

The current Foundry implementation combines `tessellatum_foundry.planning.route_review` and `tessellatum_foundry.planning.place_review` with authenticated synchronous API workflows. Road and place decisions are stored as immutable snapshots with source lineage. Reconstruction consumes selected road features and only those place anchors recovered from a checksum-verified place-review Artifact. It supports terminal anchors and intermediate place anchors in Gazette instruction order while preserving turn-restriction-aware graph search. Anchors that cannot be snapped or reached, or that precede the first named-road stage, fail closed. Candidate geometry remains unapproved.

## Foundry job and result contract

The future integration API should be asynchronous for document-to-network jobs:

- `POST /v1/route-reconstructions`: submit source Artifact refs, parsed specification ref, AOI, temporal target, network source policy and route constraints; return `job_id`.
- `GET /v1/route-reconstructions/{job_id}`: report stage, status, progress, blockers and artifact refs.
- `GET /v1/route-reconstructions/{job_id}/review`: return ordered instructions, candidates, source snippets, map features, match rationale and unresolved issues.
- `POST /v1/route-reconstructions/{job_id}/decisions`: record reviewer selections/rejections/requests for evidence with actor, time and rationale.
- `POST /v1/route-reconstructions/{job_id}/reconstruct`: execute only when required instruction decisions and anchors are resolved.
- `GET /v1/route-reconstructions/{job_id}/deliverables`: return report, route GeoJSON, segment schedule, validation report and provenance package.

These are target contracts, not claims that the endpoints currently exist. The current `POST /v1/network/routes` API is a point-to-point provider routing capability; it is not sufficient by itself to reconstruct a Gazette route from road instructions. Do not misuse it as a substitute for source-network graph reconstruction.

## Minimum deliverable package

- Gazette transcription and exact page/column/source spans.
- Route metadata and independently specified outbound/return directions.
- Ordered road/edge schedule with source feature identifiers and orientation.
- Route geometry and junction/turn sequence.
- Candidate and analyst-decision log.
- Source acquisition manifests, licence/attribution and timestamps.
- Independent validation report with unresolved/unknown items.
- Human approval record and export version.

## Safety and correctness boundaries

- OSM is a useful open network source, not legal authority for bus operation or Gazette conformity.
- Current OSM supports present-day reconstruction; a historical route-state question needs appropriately dated source data.
- Missing tags and missing restrictions are unknown, not permission or proof of absence.
- Never invent missing route stages, coordinates, connections or access rules.
- Preserve rejected candidates and analyst rationale; do not silently overwrite decisions.
- Do not publish a route with unresolved required instructions as a complete approved route.
- Large source datasets belong in configured object storage, not Git history or the application database.


## Route-first OSM acquisition (preferred)

Do not download a metropolitan or country-wide road extract to reconstruct an individual route. The preferred sequence is:

1. Resolve Gazette road instructions, termini, junctions and landmarks into ordered, reviewable waypoints. Preserve unresolved or incomplete instructions; do not invent coordinates.
2. Request a candidate route from OpenRouteService using those ordered waypoints. The Foundry adapter requests the route's OSM way IDs through the Directions `extra_info: ["osmid"]` response and records the deduplicated IDs in route provenance. The returned route is a candidate, not proof of Gazette conformity.
3. Use the integrated authenticated `POST /v1/network/routes/source-backed` workflow when route stops are sufficiently resolved. It runs the ORS candidate route, extracts its OSM way IDs, then acquires those ways, relations referencing them, and all way members of those returned relations in one targeted Overpass query. The raw response, derived road FeatureCollection, restriction relations and manifest are archived as immutable Artifacts. If the request also supplies a previously parsed `parsed_route`, the same call resolves road-name candidates against the acquired roads and creates separate immutable direction review queues. The Gazette route instructions and ORS routing stops are separate explicit inputs; Foundry does not infer one from the other. The lower-level `POST /v1/sources/openstreetmap/route-ways` endpoint remains available when way IDs are already known.
4. Compare the acquired OSM way tags/names and geometry with the Gazette instructions and ORS candidate. Missing requested route ways and missing restriction-member ways are separately reported. Supporting restriction-member ways are evidence for evaluating turns, not automatically part of the route geometry.
5. Expand the source query only when evidence shows it is necessary: a small corridor around a disconnected junction, a named place that cannot be resolved, or an incomplete/missing restriction relation. Record why the expansion was required and its exact AOI.
6. Keep ORS route geometry, ORS way-ID evidence and OSM source geometry as distinct linked evidence. Never overwrite one with another or treat an ORS shortest/fastest path as the Gazette route.

The existing bounded bbox acquisition endpoint remains available for a tightly defined local gap or small AOI. It is not the default acquisition method. The route-scoped endpoint is capped at 500 unique way IDs per request and does not accept provider URLs or arbitrary Overpass queries. If ORS returns no OSM way IDs, do not silently fall back to a city-wide download; ask for a bounded, justified AOI or another source.

This is a selective acquisition strategy, not a claim that the returned restriction set is complete. OSM may omit restriction relations, and a relation can refer to ways beyond the ORS-selected route. A targeted expansion is required when those members are needed for a specific turn check. Missing tags or relations remain unknown. Preserve ODbL attribution and assess share-alike obligations.

## Reconstructing from immutable OSM acquisition Artifacts

The authenticated `POST /v1/network/gazette/reconstruct` endpoint accepts either the existing inline `network` FeatureCollection or a pair of immutable Foundry Artifact references. The Artifact form is preferred for repeatable, source-backed work:

```json
{
  "parsed_route": { "...": "previously parsed Gazette route" },
  "network_artifacts": {
    "roads": { "artifact_id": "osm.<acquisition-id>.roads", "version": "1.0.0" },
    "restrictions": { "artifact_id": "osm.<acquisition-id>.restrictions", "version": "1.0.0" }
  }
}
```

The API verifies both Artifact checksums on read, requires the canonical Foundry spatial FeatureCollection media type and EPSG:4326 CRS for roads, requires the OSM restriction-collection role for the restriction Artifact, and rejects pairs whose acquisition IDs differ. It converts only fully resolved OSM via-node relations (one `from` way, one `to` way, and a sourced via-node coordinate) into executable graph restrictions. Incomplete, via-way, unsupported or coordinate-incomplete relations remain unresolved source evidence and are counted for manual review; they are never guessed into graph rules. The response returns source lineage (Artifact IDs, versions, checksums, acquisition timestamp/AOI, ODbL licence and attribution), plus counts of source, executable and unresolved restriction records.

The endpoint does not auto-approve candidate geometry. The response remains `candidate_needs_review` where a candidate can be constructed, and `geometry_is_operationally_verified` remains false. Restriction coverage is bounded by the original acquisition AOI; an empty or absent restriction set is not evidence that no restriction exists. OSM access tags are not legal authority for bus access. Gazette source transcription, route direction, geometry, junctions, access and data licensing still require human review.

The inline `network` form remains supported for controlled tests and small, already-reviewed inputs. Do not treat inline JSON as equivalent to a durable, independently traceable acquisition unless its provenance is separately recorded.


## Source-backed Gazette road-name resolution

When reconstruction is submitted with immutable OSM road Artifacts, Foundry resolves Gazette road instructions against the acquired road features before candidate generation. The current resolver uses exact normalized name matches across `name`, `name:en`, `official_name`, `alt_name` and `ref`; it reports each instruction as matched, ambiguous or unresolved and returns the resolved route specification and a count summary. This is evidence-backed matching, not fuzzy proof that a road is the intended Gazette segment: matching candidates remain subject to analyst review and network/topology validation. Existing analyst-supplied `matched` or `ambiguous` decisions with valid feature references are preserved during this source-backed pass rather than silently replaced. A match does not itself authorize geometry approval, and unmatched instructions remain unresolved.


## Immutable review snapshots and independent candidate validation

The authenticated review workflow exposes these current endpoints:

- `POST /v1/network/gazette/reviews/create`: resolve road-name candidates against an immutable WGS84 roads Artifact and persist one review queue Artifact per supplied direction. The source-backed route endpoint can perform this same queue-creation stage when a parsed Gazette route is included in its request.
- `POST /v1/network/gazette/reviews/decisions`: record one attributable analyst decision and write a new immutable queue snapshot linked to its parent.
- `POST /v1/network/gazette/reviews/reconstruct`: require an explicit selected source feature for every road instruction, verify that the queue was created against the exact roads Artifact, require roads and restrictions from the same acquisition, then store direction-specific candidate geometry as a separate Artifact.
- `POST /v1/network/gazette/reviews/validate`: read the candidate and its exact source-roads Artifact, run independent geometry/source-coverage checks, and persist a validation-report Artifact linked to both.
- `GET /v1/network/gazette/reports/{artifact_id}/{version}`: retrieve the immutable JSON reconstruction report, after authentication, Artifact-role verification and checksum validation.

The validation stage checks that candidate features are non-empty valid WGS84 LineStrings, coordinates are finite and in geographic bounds, every cited source feature ID resolves in the immutable roads Artifact, and candidate geometry is covered by the union of its cited source geometries within a 2 metre tolerance (with at most 1% of candidate length outside that tolerance). It also rebuilds the directed graph from the exact roads Artifact, resolves the candidate's ordered derived-edge IDs, verifies edge continuity and geometry orientation, checks one-way direction and bus-restricted edges, and replays the path against supported normalized via-node turn restrictions from the exact paired restrictions Artifact. The tolerances and individual checks are explicit in the validation report.

A successful result is named `passed_structural_source_checks`, not `validated_route`. When the candidate Artifact carries approved place-anchor lineage, validation also checks that terminal anchors lie at the candidate's start/end within their approved snap tolerances and that intermediate anchors lie on the candidate in increasing Gazette instruction order. For return directions, terminal roles are swapped while the return column's own instruction order is preserved. This verifies geometric passage through approved coordinates; it does not prove that the Gazette transcription or place identity itself is correct.

Unknown one-way or bus-access tags remain review requirements rather than proof of permission. Unsupported or incomplete restriction relations remain unresolved evidence, and an empty relation set does not prove unrestricted movement. The validator checks only the supported restriction records supplied by the paired Artifact; it does not establish complete turn-restriction coverage, legal bus access, Gazette transcription, place identity, legal conformity or operational service. Validation reports are immutable Artifacts with candidate and source checksums; they do not approve the route. The trusted application must associate the report with the current review revision and prevent stale reports from advancing the workflow.

The reconstruction endpoint also persists an immutable JSON report Artifact alongside the candidate geometry. It records route/direction identity, ordered road and connector evidence, selected road matches, terminal/intermediate place-anchor decisions, unresolved instructions and gaps, restriction diagnostics, limitations and exact source Artifact lineage. The report references the geometry Artifact rather than duplicating its bytes. Retrieve it through the authenticated report endpoint above; the report remains `not_approved` and is not the final formatted publication.

The route remains a candidate until the remaining independent checks and explicit human approval are complete.
