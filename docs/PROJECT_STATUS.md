# Project status and collaboration guide

**Last updated:** 2026-12-11  
**Status:** Living engineering tracker. Update this document when a capability, validation gate, PR dependency, or operational assumption changes.

This page is the working hand-off for contributors and future sessions. It separates implemented behavior from work that is merely proposed, in review, or not yet verified. A checked implementation item does not imply that its current branch has passed CI or is production-ready. Read [Project vision](PROJECT_VISION.md) for the broader product ambition; this tracker remains the source of truth for implementation status.

## Project intent

Tessellatum Foundry is contracts-first infrastructure for describing, composing, executing, validating, and reproducing spatial computations across engines and execution environments. Its core records are versioned Capabilities, Geo-Cells, Recipes, Runs, Artifacts, and separate Validation Reports.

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
| Network routing | Provider-neutral `network.route@1.0.0`; OpenRouteService adapter; conformance-gated implementation manifest; independent route critic; two-output Run/Artifact lifecycle; provider provenance; Recipe runner; bounded authenticated application HTTP API and non-root container on `feat/network-route-http-api-v1` | Full CI passed on `6ee67c31f477c2970b7bba70c603367b7d06f5cd` (run 48782448255): 241 tests, 1 warning, lint, schema/fixture validation, installed distribution, PostGIS and all three Docker builds. API is single-service-token only. Live provider availability, geographic coverage, usage/licensing review, multi-tenant identity, and production deployment remain unverified; no live ORS call has been made |
| Vector buffer | Shapely and PostGIS realizations; shared conformance; dedicated Run path and isolated local Docker worker | Broader CRS/geometry edge-case coverage; suitability and authoritative rights/security policy remain outside current evidence |
| Vector reprojection | Shapely/pyproj kernel; dedicated Run path and worker; independent output critic; mixed Recipe use; target-CRS-aware evidence-gated cache | Area-of-use review is proposed in PR #20; not a positional-accuracy guarantee |
| Recipe execution | Deterministic sequential topological execution; upstream Artifact and Run lineage; mixed buffer/reproject Recipe coverage | Parallel scheduling, retries/resume policy, and broader capability families |
| Local SDK and application API | LocalFoundry facade plus bounded single-service-token network.route HTTP endpoint, persistent Run/Artifact outputs, provider provenance and validation evidence; full API CI and container build passed | Multi-tenant identity, per-user quotas, generated client SDK, ingress rate limiting, deployment and operational verification |
| Raster band statistics | Initial kernel, contract, Rasterio/NumPy packaging, independent critic, and generated GeoTIFF tests are proposed in PR #21 | Not yet integrated into Run/Artifact/Recipe lifecycle. The feature branch now processes source blocks incrementally in both the kernel and independent critic, with a multi-tile regression test. This bounds working memory to a source block, but CI verification is still outstanding; very wide striped rasters can still have large blocks. Verify CI and installed distribution before treating the branch as conformant |
| Remote worker | Authenticated HTTPS transport and service exist for vector capabilities | PR #13 concurrency bound and PR #15 process-isolated hard timeouts are open; production ingress, resource policy, monitoring, secret rotation and deployment verification remain |
| Provenance / methodology | Rights declarations and lineage are recorded; buffer approximation and reprojection operation evidence are recorded | Declarations are not proof of legal permission; suitability, authoritative rights policy, security policy and accuracy assessment require additional inputs and governance |

## Active pull requests and dependency notes

All states below are a snapshot; check GitHub before acting.

- [PR #25 — provider-neutral network routing](https://github.com/stacyfuende/tesselatum-foundry/pull/25) (feat/network-route-capability-v1, draft): OpenRouteService adapter, conformance-gated implementation manifest, independent critic for route geometry and ordered stops, two-output Run/Artifact lifecycle, provider provenance, mocked worker/adapter tests, Recipe registration and LocalFoundry injection. No live ORS call or production traffic. Full CI passed on implementation head `d97cab4dc544490ab90bc647b7880cbf3bd6bca2` (workflow run 48776120364; 236 tests); live provider coverage, account access, usage/licensing, and production network behavior remain unverified before merge or external use.
- [PR #21 — first raster capability: band statistics](https://github.com/stacyfuende/tesselatum-foundry/pull/21) (feat/raster-band-statistics): contract, Rasterio/NumPy kernel, critic, packaging, tests and ADR-044. The contract JSON serialization defect was corrected in commit 0a15c8e916325398902ee231233fdbda4e463789. Windowed kernel/critic processing and a multi-tile regression test were added through commit 3b1505d4baf2332de428dc51ff609c6869e34aac; subsequent commits added non-finite floating-sample coverage, an independent critic pass across a multi-tile raster, and a tampered-output regression test. A malformed literal-newline import in the test module was found during review and corrected; the critic was also tightened to reject boolean values masquerading as integer dimensions, band counts, or pixel counts. Latest PR head known to this tracker: 6823c6422d43b8f4e204e57ecd25cdb2bc852d5d. Added a striped GeoTIFF window-aggregation regression test. GitHub Actions and combined-status queries returned no runs or statuses for this head; do not mark CI as passed. The PR explicitly says its implementation manifest is not_run and that runtime integration is follow-on work.
- [PR #20 — reprojection area-of-use coverage](https://github.com/stacyfuende/tesselatum-foundry/pull/20) (feat/reproject-area-of-use-check): extent-level comparison against PROJ operation area-of-use, including antimeridian-wrapping bounds. This is a methodological warning, not a guarantee of positional accuracy.
- [PR #13 — remote worker concurrency bound](https://github.com/stacyfuende/tesselatum-foundry/pull/13): process-local semaphore and overload response. Verify full CI and container behavior before merge.
- [PR #15 — remote worker hard timeouts](https://github.com/stacyfuende/tesselatum-foundry/pull/15): child-process isolation and server-side timeout. It is stacked on PR #13; synchronize it with the latest PR #13 head, review/merge #13 first, then retarget #15 to main and rerun CI.

PR order: resolve #13 before #15. PR #20 and #21 are independent forward workstreams and need their own CI/review. Do not merge solely because code has been committed.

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
- [ADR-045](decisions/045-provider-neutral-network-routing.md): provider-neutral network routing contract; implementation and runtime integration remain follow-on work.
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
