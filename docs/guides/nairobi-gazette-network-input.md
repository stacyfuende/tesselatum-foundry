# Nairobi road-network input for Gazette reconstruction

## Current-network source

For present-day spatial reconstruction, Foundry will use **current OpenStreetMap data**, not the TUMI April 2025 extract as its default network.

Use the source route that fits the task:

- **Targeted investigation / small area:** a bounded Overpass API query for roads and relevant tags/relations. Record the exact query, endpoint, retrieval timestamp and response checksum. Cache responses and use conservative timeouts, request size and concurrency. Overpass is read-only and suitable for selected data, not repeated country-scale bulk extraction.
- **Bulk Nairobi network:** use a current regional PBF extract, such as the daily Kenya extract from Geofabrik, then clip/import the required area locally. Record the extract's source timestamp, retrieval time, URL, byte size, SHA-256 checksum and licence/attribution.
- **Regular refresh:** only if the workload justifies it, maintain a pinned PBF base plus replication diffs and record the replication sequence/checkpoint. Do not add always-on infrastructure before there is a real need.
- **Historical state:** use a dated snapshot or OSM history source for the date being reconstructed. Current OSM cannot establish road state on 20 December 2024.

OpenStreetMap data access references:
- API and data-access overview: https://wiki.openstreetmap.org/wiki/APIs
- Extracts and replication: https://wiki.openstreetmap.org/wiki/Extracts
- API usage policy: https://operations.osmfoundation.org/policies/api/
- Geofabrik Kenya extract: https://download.geofabrik.de/africa/kenya/

Do not use the core OSM editing API for bulk extraction. A public Overpass instance is not a guaranteed production dependency. Respect provider usage policy, use a descriptive User-Agent, cache requests, apply bounded concurrency/backoff and allow the endpoint to be configured. Preserve ODbL attribution and assess share-alike obligations for produced databases.

## Implemented current OSM acquisition adapter

The first current-source connector is
`tessellatum_foundry.sources.openstreetmap.acquire_current_roads`. It uses
the read-only Overpass API for a deliberately small WGS 84 bounding box and
queries both highway ways and `type=restriction` relations.

Example:

```python
from tessellatum_foundry.sources.openstreetmap import (
    BoundingBox,
    acquire_current_roads,
)

extract = acquire_current_roads(
    BoundingBox(west=36.7, south=-1.4, east=36.9, north=-1.2),
)
# Persist these bytes in durable, versioned storage before downstream use.
raw_osm_response = extract.raw_response
road_network = extract.feature_collection
turn_restrictions = extract.restriction_relations
acquisition_record = extract.acquisition
```

The adapter enforces a maximum 0.5-degree span per axis and a 0.25-square-
degree area, uses HTTPS, a descriptive User-Agent, a bounded timeout and a
50 MiB response ceiling. Its transport is injectable, so CI tests use a
fixture response and do not call a public Overpass endpoint.

Each acquisition records the exact query and query checksum, provider endpoint,
retrieval time, OSM source timestamp, response checksum and byte size, WGS 84
area, feature/relation counts, ODbL licence and attribution. Road ways retain
their OSM IDs, versions, timestamps, changesets and original tags. Restriction
relations are returned separately rather than being flattened into road tags.
The raw response bytes are exposed for archival; callers must persist them and
the derived output in durable storage before treating the acquisition as a
reproducible input.

## Immutable Artifact archival and evidence records

Use `OpenStreetMapArtifactArchive` with Foundry's existing `FileSystemArtifactStore` to persist four immutable Artifact versions for each acquisition: the exact raw Overpass JSON response, derived road GeoJSON, separately retained restriction relations, and a machine-readable acquisition manifest. The derived artifacts link back to the raw Artifact; all carry ODbL attribution and acquisition lineage. The content-addressed store verifies checksums when bytes are read. This filesystem adapter is suitable for local development and controlled tests; production-scale source bytes still need a configured durable object-storage backend and backup/retention policy.

The source-neutral `evidence-record.schema.json` and `EvidenceRecordStore` define immutable records for Source, Acquisition, Observation, Claim, Assessment and Change Event. Acquisitions reference Sources and Artifacts; observations reference both their Source and exact Acquisition; claims retain separate supporting and contradicting observation references; assessments carry rationale and review state rather than a universal numeric truth score; change events preserve before/after references and distinguish database/source changes from inferred real-world changes. The record store is a local filesystem implementation and does not yet provide distributed concurrency, multi-tenant authorization or remote replication.

This is an acquisition primitive, not a complete Nairobi road-network import.
The adapter does not tile large areas, follow replication diffs, retry or
rotate public endpoints, or establish full relation-member coverage when
members extend beyond the requested area. Do not use it for country-scale
bulk extraction. Use a current regional PBF extract for that workload.

Missing `access`, `bus`, `psv`, direction or restriction data remains
unknown. The presence or absence of an OSM tag does not establish legal
permission or verified real-world conditions. The returned OSM snapshot is
current only as of its recorded source timestamp and retrieval time.

## Historical comparison source

The **TUMI Geodata layers, Nairobi, Kenya, 2025** archive remains useful as a separately versioned comparison source, not the current baseline.

- Dataset record: https://portal.transport-data.org/@tumi/geodata-nairobi-kenya
- Publisher: Transformative Urban Mobility Initiative (TUMI)
- Source data: OpenStreetMap, extracted 9–16 April 2025
- Dataset catalogue update: 12 August 2026 (not the OSM extraction date)
- Licence: Open Database Licence 1.0 (ODbL)
- Format / CRS: GeoJSON, WGS 84 (EPSG:4326)
- Expected road layer: `Streets/street_edges.geojson`

It is a harmonised city extract, not an official Nairobi County road register. It is later than Gazette Notice 16879 (20 December 2024), so it cannot establish the exact road state on the Gazette publication date. Retain it only if its layer structure or harmonisation is useful for comparison.

## Acquisition record and storage

Every source retrieval should create an immutable acquisition record with:

- provider/source ID and canonical URL;
- acquisition method, query or area of interest;
- retrieval timestamp and source publication/update timestamp;
- source object/version/replication sequence where available;
- content type, byte size and SHA-256 checksum;
- licence, attribution and usage restrictions;
- collector/parser version and parameters;
- coverage, known omissions and validation findings.

Store raw archives and large extracts outside GitHub and outside the Foundry application database. Derived data must retain a link to the exact acquisition record and transformation Run. A refresh creates a new version; it never overwrites the previous observation.

## Required road-network audit

Preserve source feature IDs, original tags and relation lineage. Inspect:

- Stable OSM identifiers and duplicate/missing IDs.
- Road names and aliases: `name`, `name:en`, `official_name`, `alt_name`, and `ref`.
- Direction: `oneway` / `one_way`, including reverse `-1` encodings.
- Access: `bus`, `psv`, `motor_vehicle`, `vehicle`, and `access`.
- Grade separation: `layer`, `bridge`, and `tunnel`.
- Turn restrictions and their relation/member structure.
- Geometry validity, coordinate extent, endpoint topology and source lineage.
- Source timestamp, replication sequence or snapshot identifier.

Missing tags mean **unknown**, not permitted. An empty turn-restriction collection means only that no restrictions were supplied in this input; it is not proof that no restrictions exist. A change in OSM is a change in the OSM database, not automatically a verified real-world change.

## Gazette pilot workflow

1. Parse each Gazette direction independently from the transcription fixture. Preserve exact source text and transcription-review status.
2. Resolve road names against the selected current OSM network using the conservative exact matcher in `tessellatum_foundry.planning.road_name_resolution.resolve_road_instruction_name`. It normalizes Unicode, case, punctuation and whitespace, but does not perform fuzzy, phonetic, abbreviation or spatial matching.
3. Keep multiple matching features ambiguous and absent names unresolved. A single exact feature match is only a candidate requiring analyst approval; multiple aliases on one feature remain one candidate.
4. Resolve termini, junctions and landmarks against separately sourced evidence. A unique place-name candidate is not an approved coordinate.
5. Have an analyst approve each point reference and its road snap. Record source ID, source version, coordinates, reviewer and decision.
6. Add approved `instruction_anchors` to the parsed direction. Each anchor must reference the exact road-instruction sequence it constrains.
7. Call `POST /v1/network/gazette/waypoints/instructions/reconstruct` with that selected direction and the same pinned road-network acquisition used for name resolution.
8. Review ordered road-edge lineage, unnamed connectors, direction/access uncertainty, grade separation and gaps. Keep outbound and return separate.
9. Export only after review, retaining the Gazette citation and network acquisition checksum/licence with every accepted route.

## OSINT and cross-source evidence

Road reconstruction is one vertical workflow in Foundry's wider evidence model. The architecture decision in [ADR-047](../decisions/047-live-osm-and-osint-evidence-integration.md) establishes the source-neutral pipeline:

- **Source** — publisher, platform, dataset or sensor.
- **Acquisition** — a versioned retrieval with time, query, checksum and terms.
- **Observation** — a directly extracted datum with source location and time.
- **Claim** — a proposition supported, contradicted or qualified by observations.
- **Entity/place** — organization, asset, network, event or geographic feature.
- **Assessment** — an explicit judgement with rationale, confidence, alternatives and review status.
- **Change event** — a traceable comparison between observations or assessments.

For this pilot, the evidence families are Gazette/public notices, current OSM, separately sourced terminal/landmark evidence, and relevant transport/public records. Do not collapse them into one truth score. Social media and unverified reports may be investigative leads, not standalone confirmation. Preserve both supporting and contradicting observations.

## Pilot boundaries

- Do not infer missing Route 2 return stages from its outbound text.
- Do not invent terminal or landmark coordinates from a geocoder result or visual intuition.
- Do not use provider routing to fill a disconnected gap or skip a named Gazette road.
- A connected candidate is not proof of bus legality, current service operation, timetable, or historical road accessibility.
- Do not publish a complete route while any required instruction, waypoint, access check or topology issue remains unresolved.
- Do not collect personal data indiscriminately or circumvent source access restrictions.

## Implemented structural audit

Foundry includes a non-mutating GeoJSON audit at
`tessellatum_foundry.planning.road_network_audit.audit_road_network_source`.
It checks FeatureCollection structure, line geometry, WGS 84 coordinate bounds,
stable feature identifiers, duplicate identifiers, and coverage of selected
name, direction, access and grade-separation tags. It reports unknown or
unrecognized direction values without treating them as permission.

The audit also reports a diagnostic endpoint-topology summary: valid line-part
count, unique exact-coordinate endpoints, degree-one endpoints and connected
components formed by exact 2D endpoint equality. It deliberately performs no
coordinate snapping. Near-coincident endpoints can therefore remain separate;
crossings, grade separation, routability and legal connectivity are not
established by this diagnostic.

The audit result uses:

- `rejected` when structural errors are found;
- `ready_for_review` when the input passes the structural screen.

`ready_for_review` is not a routing approval. The audit does not establish
network completeness, positional accuracy, road legality, turn-restriction
coverage, full graph connectedness, or historical validity. The regression
tests use synthetic fixtures only; they are not measurements of any Nairobi
extract.


## Human-in-the-loop reconstruction

The target product workflow is now documented in the [Route reconstruction review workflow](route-reconstruction-review-workflow.md) and [ADR-048](../decisions/048-human-in-the-loop-gazette-route-reconstruction.md). RouteTool is the review workspace; Foundry performs source acquisition, candidate generation, network reconstruction, validation and artifact/report generation. The initial `planning.route_review` module creates ordered direction-specific review queues and records explicit analyst decisions. It is a review contract only: a routable source graph, geometry reconstruction engine, persistent job API and report generator remain implementation work. The existing point-to-point `network.route` API is not a substitute for Gazette-to-network reconstruction.
