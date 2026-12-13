# Gazette core worker stage handlers

`create_gazette_core_stage_handlers()` returns deterministic handlers for the
first input and review stages. Pass this mapping to
`create_tenant_scoped_gazette_stage_executor`, then add deployment-provided
handlers for source acquisition, reconstruction, validation and report:

```python
handlers = {
    **create_gazette_core_stage_handlers(),
    "source_acquisition": acquire_and_archive_route_scoped_osm,
    "reconstruction": reconstruct_from_review_artifacts,
    "validation": independently_validate_candidate,
    "report": retrieve_verified_report,
}
```

The deployment callbacks are illustrative integration points; they are not
implemented by this module.

## Implemented here

- `route_candidate` validates the route/direction pairing, a non-empty Point
  stops FeatureCollection, and the exact checksum of a WGS84
  `place_gazetteer` Artifact. It writes an immutable direction-scoped parsed
  route Artifact and keeps route approval at `not_approved`.
- `road_review` verifies the exact queue checksum and its
  `gazette_route_review_queue` role, then pauses for human review.
- `place_review` verifies and reads the exact WGS84 gazetteer Artifact, builds
  the existing source-backed place identity queue, archives it immutably, and
  pauses for human review. Selecting a place and approving it as a geometry
  anchor remain separate analyst decisions.

All generated Artifacts are written through the authenticated tenant-bound
ArtifactStore. Parent references and source rights are retained. The handlers
do not accept tenant, project, or worker identity from request data.

## Still required

The route-scoped ORS/Overpass source acquisition, reconstruction, independent
graph validation and report retrieval still need concrete handlers in the
trusted worker runtime. Do not use a broad city/country OSM download as a
substitute. Do not infer absent Gazette instructions, connect unresolved road
stages, treat OSM tags as proof of legal bus access, or auto-approve a route.

The handlers are not a production deployment configuration. No live OSM
requests, database migrations, or service deployments are initiated here.
