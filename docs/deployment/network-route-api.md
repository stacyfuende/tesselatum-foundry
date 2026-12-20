# Foundry network-route deployment

## Zero-commitment smoke test

The root `render.yaml` is deliberately a **free-tier smoke-test Blueprint**, not a production deployment.

It creates one public Render web service in Singapore from `workers/network_route_api/Dockerfile`. Render provides HTTPS. The API still requires the service bearer token for every route request. The Blueprint disables automatic deploys so a repository push cannot silently publish new API code.

To create the temporary service:

1. Open the Render Dashboard and choose **New → Blueprint**.
2. Connect `stacyfuende/tesselatum-foundry` and select the reviewed branch containing this Blueprint.
3. Review the Blueprint before applying it. Confirm the service is named `tessellatum-foundry-route-smoke`, uses the Free plan, and has no paid disk or database.
4. Apply the Blueprint. Render will prompt for the two secret environment variables.
5. Set `FOUNDRY_API_TOKEN` to a newly generated random secret with at least 32 characters. Keep it private.
6. Set `OPENROUTESERVICE_API_KEY` to the provider key. Keep it private.
7. Wait for the Docker build and deployment to complete. Verify `GET /healthz` returns HTTP 200.
8. Configure the same Foundry token in a non-production RouteTool preview environment as `FOUNDRY_API_TOKEN`, and set `FOUNDRY_API_URL` to the Render service's HTTPS origin. Do not set these on RouteTool production.
9. Test one route for each supported profile and inspect the Run ID, provider provenance, Validation Report, leg metrics and Artifact references.

The API's `/healthz` endpoint is intentionally unauthenticated for platform health checks. It does not expose credentials or computation data.

## Important limitations of the free smoke test

- Free Render services sleep after 15 minutes without inbound traffic and may restart.
- The filesystem is ephemeral. Foundry Run and Artifact files under `/tmp/tessellatum-foundry` can disappear on restart, redeploy or spin-down.
- The endpoint is internet-reachable. The bearer token protects route execution, but this smoke test does not provide private ingress, IP allowlisting or a multi-tenant identity boundary.
- Free services are for testing, not production. Do not send customer data or rely on this deployment for durable execution records.
- Do not connect RouteTool production to this smoke-test endpoint.

## Production requirements

A production service needs an explicit operating-cost decision and a separate production Blueprint/configuration:

- Always-on paid compute (Render currently lists Starter web services from $7/month).
- A persistent disk for the FileSystemArtifactStore (Render lists SSD disks at $0.25/GB/month).
- A reviewed data backup and restore procedure; a disk alone is not a backup.
- Private networking where possible. If a public HTTPS endpoint is required for Vercel-to-Render calls, retain strong service authentication and add a gateway/firewall and request-rate controls before customer use.
- Secret rotation, provider usage limits, monitoring and alerting.
- A live end-to-end conformance run before enabling the RouteTool production environment.

Current price references: [Render service pricing](https://render.com/pricing) and [Render persistent disks](https://render.com/docs/disks). Prices can change.

No Render service is created by committing this Blueprint. Applying it in the Render Dashboard creates the resource. No RouteTool production variables or traffic are changed by this setup.
