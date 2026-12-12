# Nairobi road-network input for Gazette reconstruction

## Selected reproducible source

Use the **TUMI Geodata layers, Nairobi, Kenya, 2025** archive as the first reproducible road-network input.

- Dataset record: https://portal.transport-data.org/@tumi/geodata-nairobi-kenya
- Publisher: Transformative Urban Mobility Initiative (TUMI)
- Source data: OpenStreetMap, extracted 9–16 April 2025
- Dataset catalogue update: 12 August 2026 (this is not the OSM extraction date)
- Licence: Open Database Licence 1.0 (ODbL)
- Format / CRS: GeoJSON, WGS 84 (EPSG:4326)
- Expected road layer: `Streets/street_edges.geojson`
- Dataset citation: Transformative Urban Mobility Initiative (2026), *Geodata layers, Nairobi, Kenya, 2025*.

The archive is a harmonised city extract, not an official Nairobi County road register. OSM completeness, naming, access tags, turn restrictions and grade separation must be assessed before using it to infer bus movement. Its April 2025 snapshot is also later than Gazette Notice 16879 (20 December 2024); it can support a present-day spatial interpretation, but it cannot establish the exact road state on the Gazette publication date.

## Acquisition and storage

1. Download the ZIP resource from the dataset record above and retain the original archive unchanged.
2. The portal's public application code shows that dataset search returns CKAN resource records and that the resource API link is built from each resource ID using `/api/action/resource_show?id=<resource-id>`. The public catalogue lists this Nairobi record with ZIP format, but the resource ID and direct archive URL have not yet been retrieved in this environment.
3. Store the archive and extracted layers outside the Git repository and outside the Foundry application database. Do not commit the full GeoJSON.
4. Extract `Streets/street_edges.geojson` and retain the archive filename, retrieval date, file size and SHA-256 checksum in the project data manifest.
5. Keep the source metadata note and extraction log beside the local data copy. Do not replace the stated April 2025 reference period with the portal's later catalogue-update date.
6. For a refreshed comparison, use a separately versioned current OSM extract (for example, Geofabrik's public Kenya PBF: https://download.geofabrik.de/africa/kenya/). Do not silently mix it with the TUMI snapshot.

## Required source audit before reconstruction

Preserve every source feature ID and all original properties. In particular, inspect:

- Stable OSM identifiers and duplicate/missing IDs.
- Road names and aliases: `name`, `name:en`, `official_name`, `alt_name`, and `ref`.
- Direction: `oneway` / `one_way`, including reverse `-1` encodings.
- Access: `bus`, `psv`, `motor_vehicle`, `vehicle`, and `access`.
- Grade separation: `layer`, `bridge`, and `tunnel`.
- Turn restrictions, if supplied as a separate relation layer or extract.
- Geometry validity, coordinate extent, endpoint topology and source lineage.

Missing tags mean **unknown**, not permitted. An empty turn-restriction collection means only that no restrictions were supplied in this input; it is not proof that no restrictions exist. The graph reconstruction API must fail closed when explicit, unapplied turn restrictions are supplied.

## Gazette pilot workflow

1. Parse each Gazette direction independently from the transcription fixture. Preserve exact source text and transcription-review status.
2. Resolve road names against the TUMI street layer using the conservative exact matcher in `tessellatum_foundry.planning.road_name_resolution.resolve_road_instruction_name`. It normalizes Unicode, case, punctuation and whitespace, but does not perform fuzzy, phonetic, abbreviation or spatial matching.
3. Keep multiple matching features ambiguous and absent names unresolved. A single exact feature match is only a candidate requiring analyst approval; multiple aliases on one feature remain one candidate.
4. Resolve termini, junctions and landmarks against a separately sourced point gazetteer. A unique place-name candidate is not an approved coordinate.
5. Have an analyst approve each point reference and its road snap. Record source ID, source version, coordinates, reviewer and decision.
6. Add approved `instruction_anchors` to the parsed direction. Each anchor must reference the exact road-instruction sequence it constrains.
7. Call `POST /v1/network/gazette/waypoints/instructions/reconstruct` with that selected direction and the same road-network snapshot used for name resolution.
8. Review ordered road-edge lineage, unnamed connectors, direction/access uncertainty, grade separation and gaps. Keep outbound and return separate.
9. Export only after review, retaining the Gazette citation and the network archive checksum/licence with every accepted route.

## Pilot boundaries

- Do not use historical DigitalMatatus GTFS shapes as Gazette route geometry. That feed is historical and is a different evidence source.
- Do not infer missing Route 2 return stages from its outbound text.
- Do not invent terminal or landmark coordinates from a geocoder result or visual intuition.
- Do not use provider routing to fill a disconnected gap or skip a named Gazette road.
- A connected candidate is not proof of bus legality, current service operation, timetable, or historical road accessibility.
- Do not publish a complete route while any required instruction, waypoint, access check or topology issue remains unresolved.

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
tests use synthetic fixtures only; they are not measurements of the Nairobi
archive.
