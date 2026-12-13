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
and rationale. Selecting an identity does not yet authorize its coordinates for
geometry. The analyst must make a separate `approve_anchor` decision, which
records a maximum road-snap distance (default 50 m; bounded to 1–1000 m). Any
subsequent rejection or change of selected identity clears the prior anchor
approval. Every decision is stored as a new immutable Artifact linked to its
parent queue and source gazetteer Artifact.

An absent candidate remains unresolved. Multiple exact matches remain ambiguous
until an analyst selects one. A selected identity is not automatically promoted
to a route anchor.

## Geometry boundary

The queue reports place-identity selection and explicit anchor approval
separately. `ready_for_geometry_constraints` is true only when every candidate
entry has been selected and separately approved as an anchor. The Gazette
reconstruction endpoint consumes approved origin and destination anchors and
approved intermediate anchors when the optional `place_review_artifact` is
supplied. It verifies the place queue's route and gazetteer lineage, then snaps
each approved point to the graph within its separately approved tolerance.

An approved intermediate anchor is associated with its exact Gazette
instruction sequence and direction. Reconstruction must visit those anchors in
sequence between the surrounding named-road stages. The search is constrained
to the current Gazette road stage plus unnamed connectors and retains incoming
road identity so sourced turn restrictions remain active across anchor points.
A disconnected or out-of-tolerance anchor produces no complete candidate.
Anchors before the first named-road stage currently fail closed; they are not
silently ignored or used to infer missing instructions.

Approved anchors constrain candidate geometry but do not approve the route.
Unmatched or unapproved non-road instructions remain explicit completeness gaps.
The candidate and its immutable Artifact retain place-review lineage, anchor
decisions, snap diagnostics and source-road/restriction lineage.

In particular:

- Do not copy gazetteer coordinates into origin/destination anchors without an
  explicit `approve_anchor` decision.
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
   `POST /v1/network/gazette/places/reviews/decisions`. First use
   `decision: select` to confirm identity, then use
   `decision: approve_anchor` to explicitly authorize geometry use. Each
   decision creates a new immutable queue snapshot linked to its parent checksum.
5. Supply the latest place-review snapshot as `place_review_artifact` in
   `POST /v1/network/gazette/reviews/reconstruct` to constrain the route's
   approved terminal and intermediate place instructions. Intermediate anchors
   are matched to the selected direction's exact instruction sequence.

Both review endpoints require the service bearer token. The reviewer field is
not independently authenticated by this single-service-token API: a trusted
application backend must derive it from the authenticated user's session and
must not forward an arbitrary browser-supplied reviewer identity. The decision
endpoint accepts `decision: approve_anchor` after `select`, with optional
`max_snap_distance_m` (default 50).

The endpoint integration and end-to-end tests cover identity selection,
separate anchor approval, terminal anchors, ordered intermediate landmark
anchors, snap tolerance and turn-restriction enforcement. Candidate geometry
remains a review candidate, not a route approval or evidence of legal bus access.
