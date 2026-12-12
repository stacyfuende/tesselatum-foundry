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

## Authenticated API

The workflow is exposed through the Foundry service API:

1. Upload a GeoJSON FeatureCollection to `POST /v1/spatial/artifacts` with
   `X-Foundry-Artifact-Role: place_gazetteer`,
   `X-Foundry-CRS: EPSG:4326`, and all three rights headers:
   `X-Foundry-Source-URI`, `X-Foundry-License`, and
   `X-Foundry-Attribution`.
2. Each feature must have a stable GeoJSON `id`, Point geometry and a
   non-empty `properties.name`. The upload is bounded by the existing 20 MiB
   limit and stored as an immutable Artifact.
3. Create the queue with
   `POST /v1/network/gazette/places/reviews/create`, passing `parsed_route`
   and the immutable gazetteer Artifact ID/version.
4. Record a decision with
   `POST /v1/network/gazette/places/reviews/decisions`. Each decision creates
   a new immutable queue snapshot linked to its parent checksum.

Both review endpoints require the service bearer token. The reviewer field is
not independently authenticated by this single-service-token API: a trusted
application backend must derive it from the authenticated user's session and
must not forward an arbitrary browser-supplied reviewer identity.

The endpoint integration and end-to-end tests are now present. Place identity
selection remains deliberately disconnected from route geometry constraints;
that is the next engineering boundary, not an implicit consequence of review.
