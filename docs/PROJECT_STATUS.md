# Project status and collaboration guide

**Last updated:** 2026-12-20  
**Status:** Living engineering tracker. Update this document when a capability, validation gate, PR dependency, or operational assumption changes.

This page is the working hand-off for contributors and future sessions. It separates implemented behavior from work that is merely proposed, in review, or not yet verified. A checked implementation item does not imply that its current branch has passed CI or is production-ready. Read [Project vision](PROJECT_VISION.md) for the broader product ambition; this tracker remains the source of truth for implementation status.

## Project intent

Tessellatum Foundry is contracts-first infrastructure for describing, composing, executing, validating, and reproducing spatial computations across engines and execution environments. Its core records are versioned Capabilities, Geo-Cells, Recipes, Runs, Artifacts, and separate Validation Reports.

## Current product direction — Route Intelligence (18 December 2026)

Foundry is Tessellatum's **shared spatial computation and execution foundation**. It owns versioned spatial capability contracts, reproducible execution, immutable Run/Artifact lineage, provenance and independent validation. It is not a route-reconstruction product, general GIS application, autonomous intelligence system or complete hosted developer platform. Domain intelligence and customer workflows belong in the relevant products.

The near-term applied domain is **Route Intelligence**. Focus on understanding route networks as spatial systems: topology and connectivity, route/stop/segment relationships, service patterns where evidence exists, network measures, accessibility, coverage and gaps, change over time, source quality, uncertainty and operational decision support. Build one reproducible, evidence-backed workflow that answers a real operational question and can be consumed by RouteTool.

Gazette-based route reconstruction is an existing enabling ingestion capability. Its feature-development phase is closed; keep it in maintenance and do not make endpoint polishing, additional reconstruction demos or deployment troubleshooting a workstream unless a verified defect blocks Route Intelligence. Route reconstruction is one way to acquire route evidence, not the product definition.

The first proof should use available or bounded rights-cleared data, explicit route/network entities and provenance, reusable Foundry capabilities/Recipes, independent validation, visible limitations and a decision-ready output. Do not start large data downloads, new paid services, broad agent work or unrelated capability families without a demonstrated need.


Engineering principles:
- Capability contracts are canonical and engine-independent; implementations are registered separately.
- Schema validity is not semantic validity or methodological suitability.
- Runs snapshot exact inputs, versions, implementation identity, and provenance.
- Outputs are independently inspected before immutable Artifact registration or cache reuse.
- Fail closed on invalid CRS, geometry, band selection, non-finite data, and unverifiable claims.
- Keep local execution and remote transport boundaries explicit; do not imply a deployment is production-hardened because code exists.

## Current capability and platform inventory

| Area | Implemented / evidenced | Remaining / qualification |
|---|---|---|
| Contracts and registries | JSON Schema validation, semantic Recipe graph validation, canonical Capability registry, conformance-gated implementation registry | Continue contract evolution and installed-package checks for every new capability |
| Vector buffer | Shapely and PostGIS realizations; shared conformance; dedicated Run path and isolated local Docker worker | Broader CRS/geometry edge-case coverage; suitability and authoritative rights/security policy remain outside current evidence |
| Vector reprojection | Shapely/pyproj kernel; dedicated Run path and worker; independent output critic; mixed Recipe use; target-CRS-aware evidence-gated cache | Area-of-use review is proposed in PR #20; not a positional-accuracy guarantee |
| Recipe execution | Deterministic sequential topological execution; upstream Artifact and Run lineage; mixed buffer/reproject Recipe coverage | Parallel scheduling, retries/resume policy, and broader capability families |
| Local SDK | LocalFoundry facade over canonical registries/stores and sequential Recipe execution | Authenticated network API, multi-tenant service boundary, generated client SDK |
| Raster band statistics | Initial kernel, contract, Rasterio/NumPy packaging, independent critic, and generated GeoTIFF tests are proposed in PR #22 | Not yet integrated into Run/Artifact/Recipe lifecycle. The feature branch now processes source blocks incrementally in both the kernel and independent critic, with a multi-tile regression test. This bounds working memory to a source block, but CI verification is still outstanding; very wide striped rasters can still have large blocks. Verify CI and installed distribution before treating the branch as conformant |
| Remote worker | Authenticated HTTPS transport and service exist for vector capabilities | PR #13 concurrency bound and PR #15 process-isolated hard timeouts are open; production ingress, resource policy, monitoring, secret rotation and deployment verification remain |
| Provenance / methodology | Rights declarations and lineage are recorded; buffer approximation and reprojection operation evidence are recorded | Declarations are not proof of legal permission; suitability, authoritative rights policy, security policy and accuracy assessment require additional inputs and governance |

## Active pull requests and dependency notes

Snapshot reviewed 20 December 2026. Check the current GitHub state before acting.

### Route Intelligence and network routing
- [PR #51 — GTFS route-network intelligence audit](https://github.com/stacyfuende/tesselatum-foundry/pull/51): **merged 20 December 2026** as `c7dc3d038cd616529631cb4c245ba36473b923f5`. Ruff lint, schema/fixture validation, both GTFS-specific checks, Docker image builds and the full PostGIS test job passed after the lint repair. The merged recipe remains a prototype: only synthetic fixtures have been validated; a rights-cleared real-feed run and buyer validation are still required before customer use.
- [PR #27 — trusted network-routing application API](https://github.com/stacyfuende/tesselatum-foundry/pull/27): includes the provider-neutral `network.route@1.0.0` capability and API. The PR is draft and GitHub reports a dirty merge state. Its API tests use a fake worker; no live OpenRouteService request was made. The associated Render service is a free-tier smoke service with auto-deploy disabled, not a customer deployment. Production requires paid always-on compute, persistent storage, backups, monitoring and reviewed ingress. Reconcile branch conflicts and complete live integration evidence before merge or deployment.
- [PR #25 — provider-neutral network routing capability](https://github.com/stacyfuende/tesselatum-foundry/pull/25): substantial local capability branch with an earlier full CI pass (236 tests), but the current branch head is dirty against main after later product/status changes and has no current check runs. It requires a clean rebase/integration and fresh full CI. PR #27 contains the capability plus the HTTP API; do not merge both independently or duplicate history. No live provider request has been made.
- [PR #26 — bounded and isolated remote worker execution](https://github.com/stacyfuende/tesselatum-foundry/pull/26): current contracts-and-conformance check passes. Keep as a security/reliability prerequisite for remote worker exposure; verify runtime container behavior and production ingress before use.

### Tenant-scoped and Gazette runtime proposals
- [PR #31 — tenant-scoped PostgreSQL Run persistence](https://github.com/stacyfuende/tesselatum-foundry/pull/31) and [PR #32 — tenant-scoped Geo-Cell/Recipe catalog](https://github.com/stacyfuende/tesselatum-foundry/pull/32): their recorded CI checks pass, but each explicitly leaves part of the full multi-tenant runtime incomplete and neither migration is applied to a live database. Defer until a real hosted customer workflow requires durable tenant-scoped records and the full security boundary can be reviewed together.
- [PR #33 — tenant-scoped Gazette worker composition](https://github.com/stacyfuende/tesselatum-foundry/pull/33), [PR #43 — owner-authenticated Gazette runtime](https://github.com/stacyfuende/tesselatum-foundry/pull/43), [PR #44 — durable-job tenant isolation](https://github.com/stacyfuende/tesselatum-foundry/pull/44), and [PR #45 — tenant-safe durable job runtime](https://github.com/stacyfuende/tesselatum-foundry/pull/45) are stacked or overlapping Gazette runtime/security work. Several current checks pass, but these proposals are not an approved production system. Do not merge isolated pieces out of dependency order or apply their migrations to a live database without a reviewed staging plan.
- [PR #30 — Gazette route safety validation](https://github.com/stacyfuende/tesselatum-foundry/pull/30) and [PR #28 — Gazette network graph/source parsing](https://github.com/stacyfuende/tesselatum-foundry/pull/28) belong to the earlier Gazette reconstruction programme. Gazette feature development is closed; keep existing functionality in maintenance and revisit only for a verified Route Intelligence blocker.

### Deferred capability expansion
- [PR #22 — raster band statistics](https://github.com/stacyfuende/tesselatum-foundry/pull/22): current checks include a successful conformance run and a cancelled earlier run. The implementation manifest remains `not_run` and the capability is not yet integrated into the Run/Artifact/Recipe lifecycle. Keep deferred until an EO/raster workflow and full lifecycle integration justify it.

### Portfolio disposition
- Earlier broad product-platform proposals and Gazette discovery extensions have been closed as deferred or superseded. Their branches remain available for selective recovery; they are not active implementation commitments.
- Do not interpret open PR count as delivery progress. Prioritise one validated Route Intelligence workflow and the minimum secure infrastructure it requires.

## Raster statistics: implementation contract and next steps

The proposed raster.band_statistics@1.0.0 contract describes exact per-band statistics over all valid finite stored samples. Nodata and masked pixels are excluded. Scale, offset and unit metadata are reported, not applied. Standard deviation is population standard deviation (ddof=0). A source CRS is required. The initial output includes dimensions, selected band indexes, valid pixel count, minimum, maximum, mean, standard deviation, dtype, scale, offset and unit.

Important implementation observation: the branch initially read each entire band into memory. That has been replaced by source-block iteration in both the kernel and independent critic, with a mergeable accumulator. Working memory is now bounded by a source block and accumulator state, although unusually wide striped rasters may still expose large blocks. Before enabling large-raster workloads:
1. [x] Replace whole-band reads with block/window iteration and a numerically stable mergeable accumulator (count, min, max, mean, population variance) in the kernel.
2. [x] Keep critic validation independently implemented and windowed; it does not call the kernel.
3. [~] Add tiled and striped GeoTIFF tests, internal/external masks, nodata, non-finite floating samples, multiple bands, empty-valid-band behavior, and very large synthetic dimensions. A multi-tile exactness test is now present; broaden the edge-case matrix.
4. [~] Confirm finite output behavior for extreme numeric values and avoid integer overflow by converting window samples to float64 before arithmetic. Float64 overflow is explicitly rejected in the kernel; critic-side adversarial tests remain.
5. If future contract versions add exact quantiles/median, design a bounded-memory exact algorithm (e.g. external selection) or explicitly revise semantics; do not silently substitute approximate quantiles.
6. Only then connect the capability to canonical dispatch, Run lifecycle, Artifact persistence, Recipe execution, cache evidence, and installed package conformance. Remove the not_run gate only after the entire path is validated.

## Remote worker hardening checklist

- [ ] Review/merge PR #13 after full CI and container-level overload test.
- [ ] Rebase/retarget PR #15 onto the merged #13/main history; resolve conflicts and rerun full CI.
- [ ] Exercise timeout behavior in the actual worker container and confirm process-group termination.
- [ ] Confirm Run transitions to timed_out; verify retry creates a new attempt without rewriting prior provenance.
- [ ] Before production: private ingress, TLS, authentication/secret rotation, request and response limits, CPU/memory/process limits, network egress policy, rate limiting, logs/metrics/alerts, and operational runbooks.

## Verification and release discipline

For every PR, record:
- exact head commit SHA;
- required GitHub Actions checks and their final states;
- unit, conformance, integration, Docker/PostGIS and packaging coverage as applicable;
- whether tests were run locally or only in CI;
- known limitations and any manual deployment checks still outstanding.

Do not equate an empty status list with success. Do not claim a CI pass without a completed successful check on the current head SHA. Re-run checks after any commit that changes source, tests, schemas, manifests, or packaging.

## Suggested collaboration workflow

1. Start with this page, [the architecture](../ARCHITECTURE.md), and the [decision register](decisions/README.md).
2. Read the relevant ADR and Capability contract before changing behavior.
3. Keep each PR scoped to one capability or infrastructure concern; state dependencies and non-goals in its description.
4. Add tests at contract, kernel, independent-critic, lifecycle, and packaging boundaries as relevant.
5. Update this tracker in the same PR when status, dependencies, semantics, or next steps change.
6. Preserve explicit not_run / unverified states until conformance and runtime evidence justify promotion.

## Decision and evidence index

- [ADR-043](decisions/043-reprojection-area-of-use-coverage.md): reprojection area-of-use coverage (PR #20).
- [ADR-044](decisions/044-raster-band-statistics.md): raster band statistics scope and semantics (PR #21).
- [ADR-039](decisions/039-methodological-evidence.md), [ADR-040](decisions/040-buffer-arc-approximation.md), [ADR-041](decisions/041-buffer-arc-tolerance.md), [ADR-042](decisions/042-reprojection-operation-evidence.md): methodology and operation evidence.
- [ADR-032](decisions/032-authenticated-remote-worker-transport.md) and [ADR-036](decisions/036-remote-vector-capability-dispatch.md): remote transport and capability dispatch.

---
*This document is intentionally a living tracker, not a substitute for immutable ADRs, PR descriptions, test results, or release records.*


## CI usage policy

The repository CI workflow is intentionally pull-request-first. The full Docker/PostGIS integration suite runs for relevant pull-request changes and can also be started manually with `workflow_dispatch`. It does not automatically repeat the full suite on the merge-to-`main` push, because a normal merge has already been validated on its pull request.

The workflow ignores documentation-only changes and uses a concurrency group with `cancel-in-progress: true`, so a newer commit on the same pull request supersedes an obsolete in-progress run. This reduces wasted hosted-runner time while retaining a full pre-merge integration gate.

For local verification, contributors can run the same component checks and test suite from the repository environment. A self-hosted Actions runner is a possible later option for a trusted, privately controlled machine; do not expose a self-hosted runner to untrusted pull-request code, especially from forks. GitHub documents self-hosted runner usage as not consuming the included hosted-runner minutes, while standard hosted runner usage is free for public repositories. Billing allowances are account-level and may be shared across private repositories owned by the same account.

The current allowance notice should be checked in **Settings → Billing & licensing → Usage** to confirm whether it refers to included compute, legacy minute quota, or storage. Do not infer remaining minutes from an email percentage alone.


## Temporary GitHub Actions budget constraint

**Recorded:** 2026-11-10  
**Source:** User-reported account allowance; fewer than 200 Actions remain before the end of November 2026.

Until the monthly allowance resets:

- Treat the remaining Actions budget as scarce; do not spend it on routine confirmation or convenience reruns.
- Prefer local lint, schema validation, unit tests, targeted integration tests, Docker checks, and direct inspection where the required dependencies are available.
- Batch related source and test changes before requesting hosted verification.
- Do not use `workflow_dispatch` for routine checks. Use it only when a specific release, integration, or safety gate cannot be established locally and the result justifies the cost.
- Avoid unnecessary PR commits that each supersede an in-progress full integration run. Finish a coherent review batch before pushing.
- Preserve the pull-request-first CI policy and documentation-only path exclusions. Documentation updates should not consume a hosted run under the current workflow filters.
- Before any deliberate hosted run, inspect the current PR head and existing checks to avoid duplicating a run already in progress or completed.

This is an operational budget constraint, not a change to the quality gate: required verification must still be completed before merge or release. If the remaining allowance becomes insufficient, defer non-critical merges rather than treating missing CI as a pass.


## Product estate alignment — 20 December 2026

- **Route Intelligence** is the first applied workflow and near-term proof, not a separate generic platform. It should answer one real route/network question with rights-cleared data, explicit provenance, reproducible analysis and independently checked outputs.
- **RouteTool** is the customer-facing route-planning and network-intelligence workspace. It consumes Foundry through a narrow authenticated service boundary when that boundary is verified.
- **Tessellatum Core** remains the private application backend; it is not a second Foundry execution engine.
- **Gazette reconstruction** remains a maintained intake capability. Its feature-development phase is closed; it is not the near-term roadmap.
- **Spatial developer control plane, broad SDK ecosystem, marketplace, autonomous agent layer and unrelated capability families** are deferred until a named buyer or multiple proven consumers justify them.

### Current PR gate snapshot — 20 December 2026

- **PR #51 — GTFS route-network audit:** merged to `main` as `c7dc3d038cd616529631cb4c245ba36473b923f5`. Full CI passed after lint repair. It remains a synthetic-fixture-only prototype; a rights-cleared real-feed run and buyer validation are still required.
- **PR #27 — provider-neutral network routing plus application API:** draft; latest branch has a successful contracts-and-conformance run, but it is 14 commits behind current main and diverged from the current README, CI and project-status history. Do not merge as-is. Reconcile into a clean branch based on current main, preserve current product-roadmap decisions, then run full CI. No live OpenRouteService call or production deployment has been verified.
- **PR #25 — standalone network routing capability:** closed as superseded by PR #27. Do not merge both implementations.
- **PRs #28 and #30 — Gazette graph reconstruction and validation branch:** closed/deferred. Gazette feature development is closed; retain branches only as historical engineering material.
- **PRs #31 and #32 — tenant-scoped PostgreSQL Run and definition persistence:** closed/deferred until a contracted multi-customer workload justifies hosted multi-tenancy and its operational controls.
- **PRs #33 and #43 — cumulative Gazette runtimes:** closed/deferred; do not treat their endpoints as supported product capabilities.
- **PR #44 — intermediate durable Job security slice:** closed as superseded by PR #45.
- **PR #45 — durable tenant-safe Job runtime:** remains a draft research candidate. No migrations or Render changes are approved; defer until a named workflow requires durable asynchronous execution.
- **PR #22 — raster band statistics:** remains outside the current Route Intelligence proof. Do not prioritise additional raster work until a concrete EO/raster workflow or buyer justifies it.
- **PR #50 — spatial developer platform:** deferred; do not treat the proposed control plane as a current build commitment.

Current priority: one evidence-backed route-intelligence workflow and a clean, bounded Foundry-to-RouteTool interface. Keep hosted compute, multi-tenant persistence and operator runtimes out of scope until required by a real customer or repeated product use.
Check current GitHub state before acting; this section is a dated snapshot, not a substitute for live check status.


### Routing integration branch transition — 20 December 2026

- PR #25 is closed as superseded.
- PR #27 is retained temporarily as the historical implementation source; it is superseded by clean PR #52 based directly on current main. Close #27 after #52 has passed full CI and the integration is accepted.
- PR #52 has one commit based on current main, contains the reviewed routing capability/API change set, and GitHub reports a clean mergeable state. Its fresh `contracts-and-conformance` job is in progress. Do not merge until the job completes successfully and review is complete.


## Provider-backed network routing API — integration candidate

The provider-neutral `network.route@1.0.0` capability and bounded authenticated HTTP API are being introduced through [PR #52](https://github.com/stacyfuende/tesselatum-foundry/pull/52), rebased onto the latest mainline. The integration retains the Route Intelligence-first roadmap and does not reopen Gazette feature development or multi-tenant platform expansion.

Fresh contracts-and-conformance CI passed on the current PR head. Automated tests use mocked provider transport; no live provider request is claimed. The Render Blueprint is a free-tier smoke-test configuration only. Do not deploy for customer use, store customer data, or claim production readiness until a controlled live-provider test is completed, provider usage/licensing is reviewed, and production ingress/operations are approved.

The current RouteTool integration remains draft and must be retested against the merged API contract before promotion. Production billing, entitlements, credentials and deployments remain outside this change.


## Provider-backed network routing API — merged 20 December 2026

PR #52 was merged to `main` after the clean mainline integration passed the full `contracts-and-conformance` workflow, including lint, schema/fixture checks, Render Blueprint validation, Docker image builds and the test suite with PostGIS. Squash merge: `b94e1519cd3cc5ca3bb71239465a333638c38f97`.

The merged code provides the provider-neutral `network.route@1.0.0` contract, OpenRouteService adapter, Foundry Run/Artifact lifecycle, independent output validation, authenticated single-service-token HTTP API, bounded request/response handling and a deterministic candidate-corridor preview. PR #27 is closed as superseded; PR #25 was already closed as a duplicate implementation.

**Production boundary remains unchanged:** tests use mocked provider transport; no live OpenRouteService request has been made. The Render Blueprint is a free-tier smoke-test configuration, not production. Do not use it for customer data or durable computation. A controlled live-provider test, geographic coverage and usage/licensing review, secure ingress, persistent storage, backups, monitoring and explicit operating-cost approval remain prerequisites for production.

RouteTool is the first intended product consumer. Its narrow integration is being prepared separately; billing, Paystack, customer entitlements, connected database migrations and production deployments remain untouched.
