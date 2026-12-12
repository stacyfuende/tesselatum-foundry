# Gazette place identity review

## Purpose

Gazette route reconstruction needs to distinguish street-edge selection from the
identity of named termini, landmarks and junctions. A point gazetteer can propose
candidate records for those names, but a name match is not proof that the record
is the intended place and does not establish that a route passes through it.

The current implementation contract lives in
`tessellatum_foundry.planning.place_review`.

## Input requirements

The review builder accepts:

- A parsed Gazette route with preserved source text, route origin/destination,
  and separately ordered outbound/return instructions.
- A GeoJSON FeatureCollection containing Point features in WGS84 longitude/latitude.
- A specific immutable Foundry Artifact reference containing its artifact ID,
  version and checksum, classified as `place_gazetteer` with EPSG:4326 CRS.

Each gazetteer feature must have a stable feature ID and a non-empty
`properties.name`. Optional `properties.aliases` are explicit aliases; the
resolver does not use fuzzy matching or external geocoding.

Candidate records retain the source feature ID, canonical name, coordinates,
feature type, source/version/licence attributes and the gazetteer Artifact
reference. A caller must also preserve the Artifact's source URI, licence and
attribution in its rights metadata.

## Review semantics

The queue includes the route origin and destination when named, plus every
non-road terminal, junction or landmark instruction in each supplied direction.
It does not invent a missing direction or missing Gazette stages.

Candidates begin as pending. An analyst may select, reject or request more
evidence. Selection is exclusive within an entry and records reviewer, timestamp
and rationale. A decision snapshot should be stored as a new immutable Artifact
linked to its parent queue and source gazetteer Artifact.

An absent candidate remains unresolved. Multiple exact matches remain ambiguous
until an analyst selects one. A selected identity is not automatically promoted
to a route anchor.

## Geometry boundary

The queue reports place-identity review readiness separately from geometry
readiness. `ready_for_geometry_constraints` remains false because the current
road-sequence reconstruction path does not yet enforce selected mid-route place
coordinates as graph constraints.

In particular:

- Do not copy gazetteer coordinates into origin/destination anchors without an
  explicit reviewed integration step.
- Do not claim that a selected landmark or junction constrains the route.
- Do not use a selected place to fill a missing Gazette instruction.
- Do not interpret place identity review as network validation or route approval.

## Next integration step

The pure review contract and unit tests are in place. The authenticated HTTP
Artifact-ingestion and review endpoints still need to be wired to this contract
and exercised end-to-end before the workflow is available to a client.
