# Conversational spatial operations and professional defaults

Foundry capabilities should be callable as reusable operations from RouteTool, other Tessellatum products and an authenticated ChatGPT tool/connector. A user should be able to say, for example, "buffer these features by 500 metres" without manually configuring a GIS processing chain.

## Product principle

Automate routine, well-understood professional decisions. Preserve human control where intent, data quality, CRS suitability, policy or consequences are ambiguous.

A clear request such as a local 500 m buffer over a small WGS84 AOI can use a professional default: choose the one WGS84 UTM zone covering the full input extent, reproject, buffer in metres, and return the output to the input CRS. The plan must expose the selected CRS and assumptions. If the AOI spans multiple UTM zones, is polar/large-area, lacks CRS metadata, or has consequential use, do not guess; request an explicit decision or specialist review.

## Existing capability foundation

Foundry already registers `vector.buffer@1.0.0` and `vector.reproject@1.0.0`, with Shapely/GEOS and PostGIS buffer implementations and a versioned Run/Artifact lifecycle. Buffer requires a projected measurement CRS and matching native axis units. Conversational defaults must orchestrate these existing capabilities, not bypass their contracts or invoke Shapely ad hoc.

## Initial operation planner

`tessellatum_foundry.planning.spatial_operations.plan_vector_buffer` creates a deterministic execution plan for a buffer request. For geographic input, it selects a single covering WGS84 UTM zone and declares a reproject → buffer → reproject chain. For projected input, it retains the CRS and converts the requested linear distance to the CRS axis unit. It uses the existing buffer defaults (8 segments per quadrant, round caps/joins, 5.0 mitre limit, two-sided buffer).

The planner rejects ambiguous units, missing CRS, unsupported geographic extents and multi-zone input rather than silently guessing. It returns `planned_not_executed`: actual execution must go through registered Foundry Cells/Runs and their conformance and output validation.

## Conversational integration contract

The future authenticated server-side tool surface should expose:
- `inspect_spatial_input`: inspect Artifact metadata, CRS, geometry types, bounds, size, rights and lineage.
- `plan_spatial_operation`: interpret a structured operation request, resolve the exact capability version, apply safe defaults and return assumptions/preview.
- `execute_spatial_operation`: execute an approved plan through the registered Run/Recipe service and return output Artifact refs, validation report and map-ready data.
- `get_spatial_run`: retrieve status, outputs, provenance, warnings and validation evidence.

ChatGPT or RouteTool acts as the conversational/client layer. It should pass Artifact references rather than huge datasets where possible. Secrets remain server-side. User identity, permissions, quotas and project access are enforced by the host application. No public multi-tenant endpoint is implied by the local planner.

## Review policy

No confirmation is needed for routine reversible operations when data, units and method are unambiguous. Show assumptions and allow undo/re-run. Ask before execution when the input is ambiguous, the operation is destructive, data rights are unclear, the CRS choice is consequential, or output could drive legal, safety, engineering or policy decisions. Human review/approval remains separate from computational validation.

## Initial supported example

"Buffer these Nairobi features by 500 metres":
1. Inspect the input CRS and bounds.
2. Resolve a local WGS84 UTM zone (EPSG:32737 for the example Nairobi point).
3. Plan reprojection to EPSG:32737.
4. Plan `vector.buffer@1.0.0` with 500 metres and canonical defaults.
5. Plan reprojecting the polygon result to the input CRS.
6. Execute through the normal Foundry Run lifecycle and return the output Artifact/map preview plus provenance and validation.

The example planner currently plans but does not execute or provide a ChatGPT connector. The connector/API and end-to-end remote execution are subsequent integration work.


## Implemented authenticated planning endpoint

The existing authenticated Foundry HTTP service now exposes `POST /v1/spatial/operations/plan`. It accepts a structured `vector.buffer` request with a GeoJSON FeatureCollection, explicit input CRS and distance (metres by default), then returns the professional-default plan. The endpoint reuses the same bearer-token authentication, bounded request body, and service boundary as the existing network API.

This endpoint is planning-only. It does not persist the submitted features, create a Run, execute a Recipe, or return a buffered geometry. The next integration step is to translate the returned plan into registered Cells and a Recipe, execute through LocalFoundry's existing Run/Artifact lifecycle, and expose the resulting artifact and validation evidence. A browser or ChatGPT client must call this endpoint through a trusted backend; the service token must not be embedded in client code.


## Implemented authenticated buffer execution endpoint

The authenticated service also exposes POST /v1/spatial/operations/execute. It accepts the same structured input as the planner, stores the submitted FeatureCollection as an immutable input Artifact, resolves the exact registered vector.buffer@1.0.0 contract (and vector.reproject@1.0.0 where a geographic input needs a local projected measurement CRS), registers immutable Geo-Cells and a Recipe, and executes that Recipe through the existing LocalFoundry Run/Artifact lifecycle.

On success, the response includes the map-ready FeatureCollection, output Artifact metadata, Recipe execution ID, per-node Runs and validation reports. A failed node returns a failed execution response with its Run evidence; it does not present a failed computation as a successful result.

The endpoint is still a trusted-backend service boundary, not a public multi-tenant interface. It uses the existing bearer token and request-size/concurrency limits. Inputs may be supplied inline as GeoJSON (maximum 2 MiB) or by an immutable Foundry Artifact reference (`artifact_id` plus `version`). Artifact-reference mode verifies the stored media type and vector CRS metadata, reads the exact immutable version, and reuses it as the Recipe input rather than copying or resubmitting its geometry. An optional `input_crs` must resolve to the Artifact's declared CRS; conflicting declarations are rejected. Missing Artifact versions return not found. This removes repeated GeoJSON transfer for chained operations, although an authenticated ingestion path for creating large input Artifacts is still a separate requirement. The API actor is a service identity until host-application user identity and project authorization are integrated. Production use therefore requires deployment behind TLS, ingress rate limits and application-level authorization.


## Implemented capability discovery and execution retrieval

The authenticated service exposes `GET /v1/spatial/operations` as a catalog derived from the canonical registered vector Capability contracts. Each entry includes its exact version, description, input and output ports, parameter schema, preconditions and validation requirements. The catalog distinguishes a directly callable operation from a capability currently available only as a Recipe step; registration alone is not presented as proof of an executable API.

The service also exposes authenticated `GET /v1/spatial/operations/executions/{execution_id}`. It resolves the persisted cell Runs for an exact Recipe execution ID and returns their statuses, output Artifact metadata, validation reports and the stored GeoJSON result when available. This supports later retrieval without resubmitting the original features.

These are still bounded first integrations, not a universal spatial-operation executor. `vector.buffer` is the only operation currently exposed through the conversational plan/execute endpoints. `vector.reproject` is currently composable as a registered Recipe step, not a standalone conversational operation. Other registered vector capabilities are catalogued as registered-only until their planning, execution and validation paths are implemented. The current service-token API is not a live ChatGPT connector; a trusted host backend must mediate calls and enforce user/project permissions.


## Immutable Artifact-reference execution

`POST /v1/spatial/operations/execute` now accepts either inline `features` plus `input_crs`, or `input_artifact` with exactly `artifact_id` and `version`. The two input modes are mutually exclusive. Artifact mode requires the stored Artifact to be a Foundry spatial FeatureCollection with vector CRS metadata; it reads the exact immutable version and binds that Artifact directly into the Recipe. If a caller also supplies `input_crs`, it must agree with the Artifact's CRS. The response includes the input Artifact reference for lineage.

This enables a client to chain operations without repeatedly uploading or serializing large FeatureCollections. It does not yet provide a general upload/ingestion endpoint, per-user Artifact authorization or a multi-tenant security boundary: the current API remains a single trusted service-token boundary. Artifact references are not secrets or access grants; production callers must still enforce project/user authorization before allowing a reference to be used.

## Implemented read-only spatial Artifact inspection

The authenticated service exposes `GET /v1/spatial/artifacts/{artifact_id}/{version}/inspect`. It resolves one exact immutable Artifact version and currently accepts only Foundry spatial FeatureCollection media. The endpoint verifies the stored content checksum before parsing and returns a compact inspection summary:

- Artifact identity, version, media type, byte size, checksum and creation timestamp.
- Declared CRS, feature count, geometry types and coordinate bounds.
- Counts for null, empty, valid and invalid geometries.
- The union of property field names.

The endpoint deliberately does not return the FeatureCollection geometry payload and never modifies the Artifact. It does not infer a missing CRS, assess positional accuracy, certify data completeness or determine legal/operational suitability. A checksum failure stops inspection and returns an integrity error rather than exposing potentially corrupted content. Unknown versions return 404; unsupported Artifact media types return 415; malformed spatial content and integrity failures return 422.

Example:

```http
GET /v1/spatial/artifacts/{artifact_id}/{version}/inspect
Authorization: Bearer <service-token>
```

This is an authenticated service API for a trusted backend, not a direct browser or live ChatGPT connector. The service still uses a single service identity; production integration must add host-side user/project authorization, TLS, ingress rate limits and an appropriate storage boundary. Large Artifact ingestion remains separate work.


## Authenticated bounded spatial Artifact ingestion

The service now exposes `POST /v1/spatial/artifacts` for creating immutable input Artifacts. This is a GeoJSON FeatureCollection ingestion path, not a general-purpose geospatial file service.

Request contract:

- Bearer service-token authentication is required.
- `Content-Type` must be `application/vnd.tessellatum.spatial-feature-collection+json`.
- `X-Foundry-CRS` is required; the CRS must be resolvable by PROJ. The service records an authority/code identifier when available, otherwise WKT2.
- The body must include a non-empty GeoJSON FeatureCollection and a declared `Content-Length` between 1 byte and 20 MiB. Chunked/transfer-encoded uploads are rejected.
- Empty-only geometries and malformed geometry objects are rejected. Null geometries are counted; invalid non-empty geometries are retained with an invalid count so downstream inspection/validation can make the quality issue visible.
- Optional `X-Foundry-Source-URI`, `X-Foundry-License` and `X-Foundry-Attribution` headers preserve source and rights metadata. The source URI, when supplied, must be an absolute HTTP(S) URL.

On success the service returns 201, a generated immutable Artifact reference, its recorded checksum and a compact ingest summary. The response's checksum indicator means the checksum was recorded by the Artifact store; read-time verification is performed when the Artifact is subsequently read or inspected. Uploads can then be passed to `POST /v1/spatial/operations/execute` using `input_artifact`, avoiding repeated GeoJSON transfer.

Errors include 400 for missing/invalid request framing or missing CRS, 401 for invalid credentials, 413 for uploads above 20 MiB, 415 for unsupported media type, and 422 for malformed or unusable spatial content/CRS. This endpoint does not stream, accept arbitrary shapefiles/GeoPackages/PBFs, perform bulk imports, or provide presigned object storage. The single service-token boundary still requires a trusted host backend to enforce per-user/project authorization, TLS and ingress rate limiting.


## Authenticated bounded OpenStreetMap acquisition

The service exposes `POST /v1/sources/openstreetmap/acquisitions` to acquire a small, explicit WGS84 area from the server-configured Overpass endpoint and archive the result as immutable Foundry Artifacts.

Request:

```http
POST /v1/sources/openstreetmap/acquisitions
Authorization: Bearer <service-token>
Content-Type: application/json

{
  "bbox": {
    "west": 36.7,
    "south": -1.4,
    "east": 36.9,
    "north": -1.2
  }
}
```

The request accepts only the `bbox` object and its four numeric coordinates. It does not accept a caller-selected provider URL, query, or arbitrary Overpass statement. The adapter enforces a maximum 0.5-degree span in either dimension and a 0.25-square-degree area, requires HTTPS, applies a request timeout and caps the raw response at 50 MiB. The default provider is configured by the service, not by the caller. The transport is injectable for tests; CI does not call a public Overpass instance.

A successful response returns 201 and references to four immutable Artifacts: the exact raw Overpass JSON response, derived road GeoJSON, restriction relation collection, and acquisition manifest. It also records typed Source and Acquisition evidence, query and response checksums, retrieval/source timestamps, AOI, licence and attribution. The API returns counts and references, not the full road geometry payload.

The endpoint is an acquisition boundary, not a route-network approval system. A bounding-box query can omit turn-restriction relations whose members lie outside the AOI. OSM tags may be absent or stale; missing access tags remain unknown. The returned data does not establish legal bus access, service operation, completeness, topology, or positional accuracy. Review those issues before routing or making operational claims, and preserve ODbL attribution and assess share-alike obligations.

Errors include 400 for an invalid request shape, 401 for failed authentication, 413 for an oversized request body, 422 for an invalid/oversized AOI, 502 for an unavailable or incomplete provider response, and 500 for archival failure. No live Nairobi acquisition has been performed as part of implementation or CI.
