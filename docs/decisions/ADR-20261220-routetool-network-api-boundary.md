# ADR: RouteTool–Foundry network API boundary

- **Status:** Accepted — integration is gated on a verified Foundry HTTP API
- **Date:** 2026-12-20
- **Decision owners:** Tessellatum
- **Scope:** RouteTool directions and Foundry network-routing capabilities

## Context

RouteTool currently calculates directions through its authenticated server-side directions proxy. That proxy validates the request, enforces a durable per-user quota, calls the configured routing provider, and returns route geometry to the application.

A proposed RouteTool integration branch introduces a client for `POST /v1/network/routes`, sends a FeatureCollection of stop points, expects a particular response envelope (route, legs, provenance, validation report and artifacts), and proposes persisting a route summary.

The current Foundry repository status does not establish that contract as an implemented, authenticated, production-ready API. The Foundry README explicitly lists the authenticated network API and generated client SDK as outstanding, while describing remote worker and HTTP execution work as still requiring deployment hardening and end-to-end conformance.

A client implementation in RouteTool is not evidence that the corresponding server endpoint exists or that its request and response schemas are stable.

## Decision

**Do not merge, enable, or deploy the proposed RouteTool–Foundry network API integration until Foundry publishes and verifies the server-side API contract.**

Until that gate is met:

1. RouteTool retains its existing server-side directions provider path.
2. RouteTool's Supabase authentication, coordinate validation, request-size limit, durable per-user quota, timeout and sanitised error handling remain authoritative.
3. Foundry credentials remain server-side. They must never be sent to the browser or stored in route records.
4. No migration is added solely to persist speculative Foundry response fields.
5. RouteTool does not claim that a route has passed Foundry validation unless the response is produced by a verified Foundry service and includes independently checkable validation evidence.
6. The existing experimental RouteTool adapter remains isolated from the production path until it is reconciled with the API contract and the newer RouteTool directions proxy.

## Required Foundry deliverables before integration

Foundry must provide all of the following:

- A documented, versioned HTTPS endpoint and authentication model.
- A canonical request schema, including coordinate order, CRS, travel profile, limits and supported routing objectives.
- A canonical response schema, including route geometry, leg ordering, units, run identity, provenance, artifact references and validation evidence.
- Explicit error semantics for invalid requests, unavailable providers, quota exhaustion, timeout and failed validation.
- Tenant and user isolation rules, credential rotation guidance, request/response size limits and operational timeouts.
- Automated contract tests and an end-to-end test against the deployed service.
- Evidence that the service can be deployed and operated without requiring an unbudgeted external provider call for routine development.

The API contract must be derived from the actual Foundry implementation and tests, not copied from the proposed RouteTool client.

## RouteTool integration requirements after the gate

When the Foundry API is ready:

1. Add a server-only Foundry adapter behind the existing directions proxy.
2. Preserve RouteTool's authentication, durable quota and request validation before calling Foundry. Do not introduce a second competing quota mechanism without an explicit capacity design.
3. Keep provider selection server-side and explicit. Do not silently fall back from a failed Foundry request to another provider; fallback could change route semantics and provenance.
4. Validate returned geometry and leg metrics before exposing them to the workspace.
5. Persist only stable, versioned summary fields that are covered by an approved database migration. Keep detailed Run and Artifact evidence in Foundry and reference it by stable identifiers where appropriate.
6. Add contract tests for success, invalid geometry, missing validation evidence, provider errors, timeouts, authentication failures and quota responses.
7. Enable the integration only in a controlled Preview environment after end-to-end verification.

## Consequences

- RouteTool remains usable while Foundry's remote API is completed.
- Foundry remains the reusable spatial computation and execution foundation; RouteTool remains the customer-facing route workflow.
- The boundary prevents application code from defining a fictional or unstable Foundry API.
- The integration will take longer than simply merging the experimental adapter, but avoids coupling production behaviour to an unverified endpoint.
- No production migration, deployment, provider call or credential change is authorised by this decision.

## Revisit condition

Revisit this decision when the Foundry repository contains the implemented API route, published schemas, authentication and isolation controls, deployment configuration, contract tests and a passing end-to-end test. Update this ADR with the actual endpoint and schema version before changing RouteTool.
