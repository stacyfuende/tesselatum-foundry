# Foundry public prototype and workspace

The Vercel project `foundry-product-viewer` serves this directory as its project root. `/` is the public Foundry product surface; `/workspace.html` is the separate owner-only development workspace. The public surface includes a browser-local GeoJSON inspector and does not require Supabase authentication.

## Public and private surfaces

- Public landing and platform overview at `/`.
- Browser-local GeoJSON inspector at `/` (no file upload, persistence or account required).
- Owner-only workspace at `/workspace.html`.
- Public account registration, multi-tenant workspaces and anonymous compute are not enabled.
- The public inspector is not the Route Intelligence execution workflow; it performs local structural and coordinate inspection only.

## What is operational

- Core-backed owner authentication; no public registration or team invitations.
- RouteTool JSON and GeoJSON FeatureCollection source import.
- Private source Artifact storage in Core at `tessellatum-private/foundry/{owner_id}/inputs/`.
- One isolated Vercel Sandbox microVM per analysis run.
- Sandbox outbound network policy is `deny-all`; no user-supplied code is executed.
- Route Intelligence network-baseline workflow: WGS84 geodesic lengths, local metric geometry, stop-to-route alignment, route corridor proximity, stop proximity candidates, data-quality checks and explicit unassessed dimensions.
- Immutable result Artifacts in Core at `tessellatum-private/foundry/{owner_id}/runs/`.
- Run history is reconstructed from persisted result Artifacts; no speculative database migration is required.

## Runtime image

The API expects `FOUNDRY_RUNTIME_SNAPSHOT_ID` in the Vercel project environment. The snapshot must contain:

- The matching Tessellatum Foundry source revision.
- Python 3.11 or later.
- The Foundry package installed in editable or wheel form.
- The `shapely` extra installed.
- `pyproj` and the base Foundry dependencies.

The snapshot must be created in the `fra1` region because the API creates execution sandboxes there. Each request creates a non-persistent sandbox from that snapshot, writes the validated source Artifact, executes `tessellatum_foundry.route_intelligence`, reads the report and stops the sandbox.

## Security boundary

- Browser authentication uses the Core Supabase publishable key. This key is public by design; it is not a service-role secret.
- The API verifies the Supabase access token and requires an active `owner` row in `staff_memberships`.
- Storage access uses the same user JWT and existing owner-only Core Storage policy. No service-role key is stored in the app.
- Inputs are JSON data only. The API does not accept shell commands, scripts, package installation requests or arbitrary code.
- Sandbox networking is denied. The serverless API, not the sandbox, reads and writes Core Storage.
- Source and result objects use unique paths and `x-upsert: false`; existing runs are not overwritten.
- Source data and reports remain in the private Core bucket.

## Input formats

1. RouteTool JSON export with a top-level `routes` array. Each route needs a unique `id`, a `line` GeoJSON LineString or MultiLineString, and may include a `stops` array with `lat` / `lng`.
2. GeoJSON FeatureCollection with LineString or MultiLineString features. Use `properties.route_id`, `properties.route_name`, and optional `properties.stops`.

Coordinates must be WGS84 longitude/latitude. Inputs are limited to 5 MB and local analysis extents wider than five degrees are rejected rather than silently projected inaccurately.

## Local verification

From this directory:

```bash
npm install
node --check app.js
node --check api/health.js
node --check api/route-intelligence.js
```

From the repository root:

```bash
python -m pip install -e '.[dev,shapely]'
python -m pytest -q
```

The PostGIS and Docker-worker conformance tests remain conditional on their corresponding isolated services. The Route Intelligence tests run without either service.

## Deployment

The project is `foundry-product-viewer`, with project root `viewer/product`. The public entry point is `public/index.html`; the owner-only app is `public/workspace.html`. Configure `FOUNDRY_RUNTIME_SNAPSHOT_ID` as a server-side Production and Preview environment variable after creating and verifying the runtime snapshot. Do not expose the snapshot identifier in client-side code. The `/api/health` endpoint reports whether the server-side snapshot is configured without returning its value.
