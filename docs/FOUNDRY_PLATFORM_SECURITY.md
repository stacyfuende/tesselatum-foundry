# Foundry Platform — Security, Governance and Operations

**Version:** 1.0-draft  
**Status:** Target requirements. Current deployment is an owner-only preview and does not meet the complete hosted-platform requirements.

## 1. Security objectives

- Tenant isolation across Workspaces, Projects, Artifacts, Runs and Deployments.
- Least-privilege access for humans, service clients and workers.
- No untrusted code or data can access control-plane secrets.
- Immutable provenance and auditable state transitions.
- Explicit network, data residency, resource and retention policies.
- Fail closed when authorization, dependency identity or validation cannot be established.

## 2. Identity and tenancy

### Current stage
The application uses Tessellatum Core authentication and verifies the active owner membership. This is appropriate for a private internal preview only.

### Target model
- Workspace is the tenant boundary.
- Membership roles: owner, admin, developer, analyst, operator, viewer and service identity, with scoped permissions.
- Project permissions can narrow Workspace permissions but cannot widen them.
- Service identities are non-human, revocable, scope-limited and separately audited.
- Public registration is not enabled by default.
- Cross-Workspace sharing requires explicit Artifact/package grants and an auditable recipient.
- Private pursuits, institutional data and customer data are never implicitly shared.

RLS and server authorization must be tested for both positive and negative cases. UUID secrecy is not authorization.

## 3. Artifact governance

Every Artifact records:
- owner Workspace and Project;
- immutable version and checksum;
- media type, byte size and content encoding;
- spatial type, geometry/raster metadata, CRS and units when applicable;
- temporal coverage and resolution where known;
- source, capture/creation time and transformation lineage;
- declared licence, restrictions and rights evidence;
- data classification and retention policy;
- validation state and unassessed dimensions.

Upload pipeline:
1. create scoped upload session;
2. enforce size, file-type and declared media type;
3. stage in quarantine;
4. inspect archive paths, parser safety and malformed content;
5. extract metadata and compute checksum;
6. apply content/security and spatial validation;
7. register immutable Artifact version;
8. make it available only under the resulting policy.

Do not treat file extension or user-supplied metadata as proof of content or permission.

## 4. Execution isolation

- Workers run in isolated processes/containers/microVMs with explicit CPU, memory, scratch, wall-time and output limits.
- Network egress is denied by default; allow only declared, policy-approved destinations.
- No worker receives Core service-role keys, Vercel tokens or unrelated customer credentials.
- Credentials are scoped to one Run and injected through a controlled broker only when required.
- Worker images are pinned by digest and scanned; implementations are pinned by version and manifest checksum.
- Untrusted code is not admitted into the shared trusted worker pool.
- Capability implementations are reviewed and conformance-tested before registry admission.
- A worker can read only the exact input Artifacts authorized for its Run and can write only its assigned output namespace.
- Sandbox teardown and temporary data cleanup are verified and observable.

The current Route Intelligence API runs JSON input in a Vercel Sandbox with `deny-all` networking. It does not execute user-supplied code. That is a useful restricted proof, not the complete execution security model.

## 5. Network and provider policy

Network access is a property of an implementation and Run policy, not a global worker default that every workload can bypass.

- Default: deny all egress.
- Optional: explicit host/protocol/port allowlists with expiry and audit.
- Provider adapters hold credentials outside the computation process where possible.
- Downloads are bounded by size, time, host and declared licence.
- Prevent SSRF, DNS rebinding, private-address access, metadata endpoint access and arbitrary redirect chains.
- Log the provider, endpoint class, request purpose and data volume without logging secrets or sensitive payloads.

## 6. Validation and trust

Validation stages remain distinct:
1. schema;
2. references and dependency resolution;
3. graph and port compatibility;
4. spatial metadata and geometry/raster integrity;
5. execution/output conformance;
6. methodological suitability;
7. rights and security policy.

Every report distinguishes passed, failed, warning, not assessed and requires review. A platform-wide green badge cannot replace operation-specific evidence. A recorded licence is not proof of legal permission. A valid geometry is not proof that a route is operational or accessible.

## 7. Secrets and service credentials

- Secrets are stored in a managed secret store and referenced by opaque IDs.
- Secrets are never serialized into Artifact metadata, Geo-Cells, Recipes, logs or package manifests.
- Environment separation: development, preview and production credentials are distinct.
- Rotate and revoke credentials without changing immutable Recipe definitions.
- Audit secret access and deployment configuration changes.
- Browser applications use publishable keys only and rely on server-side authorization and RLS.

## 8. Observability and incident handling

Capture:
- structured Run and node events;
- worker assignment and runtime identity;
- duration, CPU, peak memory, scratch and bytes read/written where available;
- API latency, queue age/depth and worker saturation;
- validation outcomes and repeated failure patterns;
- Deployment health, endpoint error rates and revision changes;
- audit events for access, policy and secret changes.

Operational states must distinguish platform health from data/methodological validity. Redact secrets and apply log retention controls.

Incident workflow:
1. detect and scope;
2. stop or quarantine affected worker/deployment;
3. preserve Run, event and Artifact evidence;
4. revoke compromised credentials;
5. identify affected Workspaces and Deployments;
6. notify affected customers under the eventual service policy;
7. remediate, validate and record post-incident actions.

## 9. Retention and deletion

- Immutable Run history is retained according to Workspace policy and legal requirements.
- Artifact deletion creates a tombstone/audit event and respects legal holds.
- Temporary worker files are ephemeral and cleaned after Run completion.
- Snapshot and runtime-image retention is separate from customer Artifact retention.
- Cross-region replication and backups are disclosed and policy-controlled.
- Package exports omit private inputs unless the publisher has explicit redistribution rights.

## 10. Cost governance

Each Run declares resource ceilings and reports actual use where measurable. Project policies define maximum input bytes, CPU, memory, scratch, duration, concurrency and egress.

The current Vercel Sandbox integration is an adapter experiment. Vercel's current public plan/pricing material lists Sandbox included usage and overage pricing, but Hobby is explicitly for personal, non-commercial use. A commercial Foundry service must not be represented as free commercial production on Hobby. Keep the platform provider-neutral and use a commercially eligible runtime plan or another compliant execution host before customer-facing commercial use.

No paid runtime, data provider or database tier is to be activated without an explicit budget decision. The zero-budget development path is local execution, small permitted fixtures and preview-only hosted components within plan terms.

## 11. Provider reference notes

Vercel Sandbox is a suitable adapter for bounded, isolated jobs, not a universal spatial compute plane. Its public documentation describes ephemeral microVMs, snapshots and resource controls: https://vercel.com/docs/sandbox. Current pricing and plan terms are published at https://vercel.com/pricing; Hobby is restricted to personal, non-commercial use. Vercel Queues and Workflow can be evaluated as managed delivery/orchestration adapters, but their semantics must sit behind Foundry interfaces: https://vercel.com/docs/queues and https://vercel.com/docs/workflows. Recheck plan limits, region availability and pricing before any deployment decision.

## 12. Release gates

A hosted multi-tenant release requires:
- threat model and abuse cases reviewed;
- tenant RLS and API authorization tests;
- upload quarantine and parser limits;
- worker isolation and network policy tests;
- dependency and image pinning;
- durable queue and duplicate-delivery tests;
- idempotent Run creation and immutable retry semantics;
- backup, restore and deletion verification;
- rate/resource quotas and spend alerts;
- endpoint authentication and key rotation;
- logs/metrics/traces and incident runbook;
- documented data residency, retention and support policy;
- load and failure testing in the intended paid/compliant environment.
