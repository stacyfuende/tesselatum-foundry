# Foundry public platform prototype — 2028 direction

**Status:** Product architecture direction for the 2026–2028 prototype.  
**Product:** Tessellatum Foundry.  
**North star:** Unified infrastructure for spatial data.

## Product definition

Foundry is a spatial developer platform. It provides shared infrastructure for spatial data, reusable operation contracts, declared computations, workflow composition, isolated execution, validation and reproducible outputs.

It is not a private Tessellatum admin dashboard, a single-purpose Route Intelligence application, or a generic GIS desktop replacement. Route Intelligence is the first domain application built on Foundry's platform primitives.

The prototype must be understandable and useful to a visitor who has no Tessellatum account. The 2028 target is a public platform where external developers, researchers, institutions and product teams can create workspaces, use capabilities, run spatial workflows and build applications within clear access, resource and data-governance boundaries.

## Product surfaces

### 1. Public Foundry

The public surface is the product's front door. It must explain the platform, expose accurate capability and application status, provide technical documentation and offer useful no-account exploration. It must not present planned features as shipped.

The first public utility is a browser-local GeoJSON inspector. It accepts GeoJSON Feature and FeatureCollection documents, inspects LineString and MultiLineString coordinates, reports coordinate extent, vertex counts and approximate geodesic length, and draws a local geometry preview. Files remain in the visitor's browser; the utility does not upload or persist them. This is a deliberately narrow, real public capability, not a simulated Foundry execution.

### 2. Authenticated workspace

The workspace is a client of Foundry APIs, not the platform itself. It contains projects, artifacts, capabilities, computations, workflows and executions relevant to the signed-in account or organisation.

The current owner-only workspace remains an internal development environment. Its existing private bucket, staff membership check and owner-only execution API must remain unchanged until a deliberate multi-tenant migration is designed and tested.

### 3. Platform services

The platform services own canonical schemas and APIs for:
- Artifact identities and immutable versions.
- Capability contracts and independently versioned implementations.
- Computation declarations and input/output bindings.
- Workflow definitions and dependency graphs.
- Execution attempts, events, resource accounting and retry lineage.
- Validation reports, provenance, licensing and policy decisions.

The UI must consume these canonical contracts. It must not invent its own incompatible data model.

### 4. Domain applications

Applications package platform primitives into domain-specific products. Route Intelligence is the first application. Future application areas may include Earth Observation, Environmental Intelligence, Infrastructure Intelligence and Spatial Data Operations. These remain directions until implemented and verified.

## Public-to-platform maturity path

| Stage | Product outcome |
|---|---|
| Prototype foundation | Public product surface, useful local tools, clear platform model, canonical contracts and a working first domain workflow |
| Developer preview | Documentation, examples, API contracts, inspectable capabilities, reproducible sample workflows and controlled test execution |
| Private beta | External accounts, isolated personal workspaces, quotas, audit trails, support and explicit data retention |
| Public platform | Self-serve onboarding, published APIs/SDKs, capability catalogue, usage controls, billing, organisation workspaces and stable service commitments |

Dates are planning horizons, not delivery promises.

## Public access and security principles

Public access must not mean public access to every dataset, execution or workspace.

- Visitors can read public documentation and use explicitly public tools without signing in.
- Each account or organisation receives a separately authorised workspace.
- Artifact access is private by default. Public sharing requires explicit publication of a specific immutable version.
- API requests are authorised server-side; client-supplied account or tenant IDs are never trusted.
- Execution runs in isolated workers with deny-by-default network policy, resource ceilings, timeouts and usage accounting.
- Public compute requires rate limits, abuse controls, quotas and cost attribution before it is enabled.
- Public datasets and examples carry provenance, licence and synthetic/real-data labels.
- Secrets, service-role credentials and runtime snapshot identifiers never enter browser code.
- Every execution records exact input versions, capability/implementation versions, parameters, runtime and output checksums.
- Failed, unassessed and requires-review validation outcomes remain distinct from passed results.

## Current boundary

The current app has an owner-only workspace, private Supabase Storage, owner-verified Route Intelligence execution and a Vercel Sandbox boundary. This is not a public multi-tenant architecture. It must not be made public by simply removing the owner check or changing the private bucket policy.

The public GeoJSON inspector is browser-local and intentionally does not use the private workspace API. The current authenticated workspace is served separately at `/workspace.html`.

Public account creation, tenant provisioning, shared/public artifact publication, anonymous compute, quotas, billing and public API keys are not implemented by this prototype.

## Build order

1. Establish the public product surface and separate it from the private owner workspace.
2. Make one genuinely useful no-account tool available without exposing private services.
3. Stabilise and verify the first Route Intelligence workflow and health/runtime reporting.
4. Align workspace pages and APIs with canonical Artifact, Capability, Computation, Workflow and Execution contracts.
5. Add a source/evidence register and route reconstruction with human review.
6. Design multi-tenant identity, organisation membership, storage isolation and public sharing policies.
7. Add metering, quotas, rate limits, audit events and cost controls before external compute access.
8. Publish documentation, SDK/API contracts and a limited developer preview.
9. Expand public availability only after security, reliability, support and unit economics are demonstrated.

## Acceptance criteria for the prototype

- A visitor can understand what Foundry is without signing in.
- A visitor can use the public GeoJSON inspector without uploading data to Tessellatum.
- A visitor can distinguish implemented, early, planned and future functionality.
- The private workspace remains owner-restricted.
- Public routes do not expose private artifacts, membership records, runtime configuration or execution endpoints.
- No public-facing screen claims that an unimplemented capability is operational.
- The first domain application is visibly an application on Foundry, not a substitute for the platform.
