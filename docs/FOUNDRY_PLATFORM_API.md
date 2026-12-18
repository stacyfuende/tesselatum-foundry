# Foundry Platform — API and SDK Specification

**Version:** 1.0-draft  
**Status:** Target API contract; endpoints are proposed unless explicitly marked implemented.

## 1. Design goals

- OpenAPI-described, versioned HTTP API.
- Language-neutral canonical JSON contracts.
- Consistent Workspace and Project scoping.
- Idempotent Run creation and immutable execution history.
- Asynchronous execution for non-trivial workloads.
- Stable Artifact references and checksums.
- Explicit validation evidence and unassessed dimensions.
- Server-to-server access for Tessellatum products.
- No exposure of worker credentials or storage secrets to browsers.

Base path: `/v1`.

## 2. Authentication and authorization

Browser users authenticate through Tessellatum Core identity. Foundry APIs validate the Core-issued token and resolve active Workspace membership and Project permissions.

Service clients use short-lived, scoped credentials or signed service identity. Long-lived shared bearer tokens are transitional only and must be rotated, scoped and auditable.

Every request resolves:
- actor identity;
- Workspace;
- Project;
- permission/action;
- data classification;
- applicable resource and execution policy.

Authorization is enforced server-side and in storage policy. Client-side visibility is not a security boundary.

## 3. Resource endpoints

| Method | Endpoint | Purpose | Status |
|---|---|---|---|
| GET | `/v1/health` | Liveness/readiness metadata | Initial health endpoint exists in app |
| GET/POST | `/v1/workspaces` | List/create accessible Workspaces | Proposed |
| GET/POST | `/v1/projects` | List/create Projects | Proposed |
| GET/POST | `/v1/artifacts` | Register/list Artifact metadata | Proposed |
| GET | `/v1/artifacts/{id}/versions/{version}` | Retrieve exact Artifact metadata | Proposed |
| POST | `/v1/artifacts/uploads` | Create scoped upload session | Proposed |
| POST | `/v1/artifacts/{id}/validate` | Run metadata and content checks | Proposed |
| GET | `/v1/capabilities` | Discover canonical contracts | Local registry exists; network API proposed |
| GET/POST | `/v1/cells` | Read/create immutable Geo-Cell definitions | Local storage exists; network API proposed |
| GET/POST | `/v1/recipes` | Read/create immutable Recipe definitions | Local storage exists; network API proposed |
| POST | `/v1/recipes/{id}/validate` | Validate exact Recipe version | Proposed |
| POST | `/v1/runs` | Create an asynchronous Run | Proposed |
| GET | `/v1/runs/{run_id}` | Read Run state and lineage | Local SDK exists; hosted API proposed |
| POST | `/v1/runs/{run_id}/cancel` | Request cancellation | Proposed |
| POST | `/v1/runs/{run_id}/retry` | Create a new linked attempt | Proposed |
| GET | `/v1/runs/{run_id}/events` | Read execution event stream | Proposed |
| GET | `/v1/validation-reports/{id}` | Retrieve evidence report | Local records exist; network API proposed |
| GET/POST | `/v1/deployments` | List/create Deployment revisions | Proposed |
| POST | `/v1/deployments/{id}/promote` | Promote validated revision | Proposed |
| POST | `/v1/deployments/{id}/rollback` | Reactivate prior revision | Proposed |
| GET | `/v1/deployments/{id}/health` | Deployment health | Proposed |
| GET | `/v1/usage` | Read measured resource use | Proposed |

Existing backend APIs for specific capabilities and Route Intelligence must be inventoried and reconciled before adding overlapping routes. Do not create a second route service with different semantics.

## 4. Run creation request

Example proposed request:

```http
POST /v1/runs
Authorization: Bearer <core-or-service-token>
Idempotency-Key: 9d0f...
Content-Type: application/json
```

```json
{
  "project_id": "mobility-network",
  "recipe": { "recipe_id": "route-network-baseline", "version": "1.0.0" },
  "inputs": [
    {
      "port": "network",
      "artifact": { "artifact_id": "nairobi-network", "version": "2026-12-18" }
    }
  ],
  "execution": {
    "mode": "preview",
    "region": "fra1",
    "limits": { "cpu_seconds": 120, "memory_bytes": 2147483648, "scratch_bytes": 5368709120 }
  },
  "validation_policy": "spatial-standard@1"
}
```

Accepted response (not a completed Run):

```json
{
  "run_id": "run_01...",
  "status": "queued",
  "created_at": "2026-12-18T12:00:00Z",
  "links": {
    "self": "/v1/runs/run_01...",
    "events": "/v1/runs/run_01.../events"
  }
}
```

The server MUST persist the Run before dispatch. Repeating a request with the same idempotency key and same request hash returns the original accepted Run; reusing the key with a different request body returns a conflict.

## 5. Run response

The Run response exposes:
- immutable Run identity and attempt;
- state and timestamps;
- exact Recipe, Cell, Capability and implementation references;
- input Artifact versions and checksums;
- worker/runtime identity and region;
- per-node events and log references;
- output Artifact versions and checksums;
- Validation Report references;
- resource usage and cost attribution where available;
- structured error code and retryability;
- unassessed dimensions.

A successful worker exit MUST NOT be represented as an overall validation pass unless independent validation passed.

## 6. Deployment API

A Deployment is a pinned release, not a mutable alias to a Recipe's latest version.

Create request requires:
- exact Recipe and dependency lock;
- runtime profile and implementation pins;
- endpoint request/response contract;
- authentication and authorization mode;
- rate/resource quotas;
- data residency and region policy;
- required validation policy and acceptance test suite.

Promotion is a deliberate state transition. Rollback activates an earlier immutable revision and emits an audit event. Existing Runs retain their original Deployment revision reference.

## 7. Event model

Events are append-only and ordered by a monotonic sequence within a Run:
- run.accepted;
- run.queued;
- run.worker_assigned;
- run.started;
- run.node_started;
- run.node_completed;
- run.validation_started;
- run.validation_completed;
- run.artifact_committed;
- run.succeeded;
- run.failed;
- run.cancel_requested;
- run.cancelled;
- run.timed_out;
- run.retry_created.

Events include timestamp, sequence, actor/system, Run ID, node ID when applicable, and structured details. Sensitive payloads and secrets MUST NOT be written to logs.

## 8. SDK and CLI

### Python SDK
The current local `LocalFoundry` SDK remains a useful first interface. Evolve it into:
- local mode for reproducible development;
- remote mode using the same contracts and API;
- typed objects for Artifact, Capability, Geo-Cell, Recipe, Run and Validation Report;
- streaming/polling Run status;
- Artifact upload/download through scoped sessions;
- deterministic package import/export;
- explicit client-side retries only for idempotent operations.

### CLI target

```bash
foundry login
foundry project create mobility-network
foundry artifact push ./network.geojson
foundry recipe validate route-network-baseline@1.0.0
foundry run create route-network-baseline@1.0.0 --input network=artifact:nairobi-network@2026-12-18
foundry run logs run_01...
foundry run artifacts run_01...
foundry deploy create route-network-baseline@1.0.0 --environment preview
foundry deploy promote deployment_01
foundry deploy rollback deployment_01 --to revision_3
```

CLI commands above are interface targets, not claims of current availability.

## 9. Compatibility and error semantics

Use stable machine-readable codes, HTTP status semantics and structured error bodies. Breaking contract changes require a new major version. Additive optional fields are minor-compatible. Deprecated fields receive a documented removal window.

Never silently:
- substitute a different Capability version;
- select an untested implementation;
- change CRS or units;
- drop provenance;
- bypass validation;
- retry a non-idempotent operation;
- return a partial output as complete.
