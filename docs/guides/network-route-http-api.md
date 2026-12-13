# Foundry network routing HTTP API

**Endpoint:** `POST /v1/network/routes`  
**Capability:** `network.route@1.0.0`  
**Purpose:** A trusted application backend can request a network route without knowing which provider implements the capability.

## Start the service

Install Foundry, then configure secrets only in the service environment:

```bash
export FOUNDRY_API_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export OPENROUTESERVICE_API_KEY="..."
export FOUNDRY_DATA_DIR="/var/lib/tessellatum-foundry"
export FOUNDRY_API_HOST="127.0.0.1"
export FOUNDRY_API_PORT="8080"
export FOUNDRY_API_MAX_CONCURRENCY="4"

foundry-network-route-api
```

The data directory must be on persistent storage. The API token must contain at least 32 characters. The service refuses to start without both the API token and provider key. A non-root container image is provided at `workers/network_route_api/Dockerfile`; build it from the repository root with `docker build -f workers/network_route_api/Dockerfile -t tessellatum-foundry/network-route-api:local .`. Mount a persistent volume at `/var/lib/tessellatum-foundry` and supply both secrets at runtime.

## Request

The API is intended for server-to-server calls from an authenticated application backend. It accepts a GeoJSON FeatureCollection and provider-neutral capability parameters.

```http
POST /v1/network/routes HTTP/1.1
Authorization: Bearer <FOUNDRY_API_TOKEN>
Content-Type: application/json
```

```json
{
  "stops": {
    "type": "FeatureCollection",
    "features": [
      {
        "type": "Feature",
        "id": "origin",
        "geometry": {"type": "Point", "coordinates": [36.8219, -1.2921]},
        "properties": {}
      },
      {
        "type": "Feature",
        "id": "destination",
        "geometry": {"type": "Point", "coordinates": [36.9, -1.25]},
        "properties": {}
      }
    ]
  },
  "travel_profile": "car",
  "objective": "fastest",
  "round_trip": false
}
```

Supported profiles are `car`, `bicycle`, and `pedestrian`. Objectives are `fastest` and `shortest`. Optional hard limits are `max_route_distance_m` and `max_route_duration_s`. Stop features must have unique stable string IDs and 2D WGS84 longitude/latitude coordinates. The request body is limited to 2 MiB.

## Successful response

A successful response includes the Foundry Run ID, route geometry, ordered leg metrics, provider provenance, independent Validation Report, and the immutable output Artifact references.

```json
{
  "run_id": "run:<id>",
  "status": "succeeded",
  "route": {"type": "FeatureCollection", "features": []},
  "legs": {
    "type": "NetworkRouteLegCollection",
    "legs": [
      {
        "sequence": 0,
        "from_stop_id": "origin",
        "to_stop_id": "destination",
        "distance_m": 12000,
        "duration_s": 900
      }
    ]
  },
  "provenance": {
    "provider_id": "openrouteservice",
    "provider_profile": "driving-car"
  },
  "validation_report": {"overall_status": "passed"},
  "artifacts": {
    "route": {"artifact_id": "artifact:<run>:route", "version": "1.0.0"},
    "legs": {"artifact_id": "artifact:<run>:legs", "version": "1.0.0"}
  }
}
```

The example omits other provider and validation fields. Treat route and legs as separate outputs; do not reconstruct metrics from geometry.

## Immutable Artifact content retrieval

Trusted backend services may retrieve an exact immutable JSON or spatial FeatureCollection Artifact version:

`GET /v1/spatial/artifacts/{artifact_id}/{version}/content`

The response body is the original stored bytes. It includes `X-Artifact-Id`, `X-Artifact-Version` and `X-Artifact-Checksum` headers so the caller can retain the exact evidence reference. The endpoint verifies the stored Artifact integrity before returning content and sends `Cache-Control: no-store`. It returns 404 for an unknown version, 415 for unsupported media types and 422 when integrity verification fails.

This endpoint uses the same single service token as the rest of this HTTP API. It is intended for a trusted backend only; it is not a browser-facing or tenant-authorized Artifact browser. A multi-tenant operator UI must retrieve content through the authenticated tenant-scoped gateway and ArtifactStore, not expose this service token to a browser.

## RouteTool integration boundary

RouteTool (or another product) should call this endpoint only from its own server-side route handler. Its browser must never receive `FOUNDRY_API_TOKEN` or `OPENROUTESERVICE_API_KEY`.

A RouteTool backend request should:

1. Authenticate the user with RouteTool's existing session.
2. Enforce the product's account-level usage policy before dispatch.
3. Send the ordered stop FeatureCollection and provider-neutral profile/objective to Foundry.
4. Map Foundry's `route`, `legs`, `run_id`, provenance and Validation Report into the RouteTool response.
5. Preserve a failed Run's typed error and retryability; never substitute straight-line geometry.
6. Keep the Foundry service token in a server-only environment variable.

Example server-side call:

```js
const response = await fetch(
  new URL("/v1/network/routes", process.env.FOUNDRY_API_URL),
  {
    method: "POST",
    headers: {
      Authorization: `Bearer ${process.env.FOUNDRY_API_TOKEN}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      stops,
      travel_profile: "car",
      objective: "fastest",
    }),
    cache: "no-store",
  },
);
const result = await response.json();
if (!response.ok) {
  throw new Error(result.error?.message || "Foundry route calculation failed.");
}
```

Do not put provider names, provider credentials, or provider-specific profile strings in RouteTool's public request contract. Foundry owns provider selection and mapping.

## Security and operational limits

This first HTTP boundary is deliberately a **single trusted-service-token API**, not a public multi-tenant platform. The token authenticates the calling application as a whole; it does not identify individual users or enforce per-user quotas. RouteTool remains responsible for user authentication, entitlements and account-level limits.

Before external production use, deploy behind TLS and a private ingress; apply network-level rate limiting, request timeouts, CPU/memory/process limits, secret rotation, monitoring and backups for the persistent data directory. Restrict who can reach the service. Do not expose it directly to browsers or the public internet. The built-in concurrency semaphore and 2 MiB body limit are defense-in-depth, not a substitute for ingress controls.

`GET /healthz` is a liveness check only; it does not make a provider request or prove provider availability. No live provider call is made by the automated tests.


## Candidate corridor design preview

Before asking the routing provider to calculate geometry, a trusted application may ask Foundry to assemble candidate stop sequences from an explicit, weighted stop-link graph:

`POST /v1/network/designs/preview`

The request uses `stops`, `links`, and `terminal_pairs`. Each link has `from_stop_id`, `to_stop_id`, and positive `cost_m`; links are bidirectional unless `one_way: true`. Optional `required_stop_ids` are visited in the exact supplied order. Optional `prohibited_links` remove a connection in both directions.

The planner returns the minimum-cost candidate sequence for each terminal pair, or an explicit `unroutable` result when a required segment has no path. It is deterministic and bounded (200 stops, 2,000 links, 50 terminal pairs). It does not infer connections from coordinate proximity.

This endpoint is a design preview, not a network.route Run: it does not create road geometry, travel-time estimates, or immutable route Artifacts. The application should review the candidate sequence and submit it to `POST /v1/network/routes` for provider-derived geometry, leg metrics, provenance, and independent validation. Link costs must come from an identified network dataset; the planner does not claim they are observed road distances unless the source data establishes that.
