# Tessellatum Foundry — Product Specification

**Version:** 1.0-draft  
**Date:** 18 December 2026  
**Status:** Product direction approved for architecture and implementation planning; this document does not imply that proposed platform features are implemented.

## 1. Product definition

**Tessellatum Foundry is the developer platform for spatial systems.** It gives developers, analysts, institutions and product teams a common place to turn spatial data and computational methods into reliable, reusable, deployable spatial services and applications.

The product ambition is comparable to what Vercel did for web application delivery: remove the infrastructure glue between source, build, preview, deployment, operation and reuse. Foundry applies that developer experience to spatial data and computation.

Foundry is not a GIS desktop replacement, a hosted notebook, a route-analysis product, a single geoprocessing engine, or an AI chatbot. It is the platform layer that makes spatial work buildable, composable, testable, deployable and operable.

**Product promise:** Bring spatial data and methods. Build a workflow. Preview the result. Validate it. Deploy it as a reusable service. Observe and improve it.

## 2. Product principles

1. **Spatial semantics first.** CRS, units, geometry type, temporal extent, scale, accuracy, topology, lineage and rights are first-class metadata—not incidental file properties.
2. **Contracts before engines.** A Capability contract is stable and engine-independent. Implementations are replaceable and admitted through conformance.
3. **Preview before publish.** A developer can inspect inputs, intermediate outputs, validation evidence and limitations before a workflow is promoted.
4. **A Run is not a Deployment.** A Run is one immutable computation attempt. A Deployment is a managed, version-pinned service that can accept repeated requests.
5. **Reproducibility is a platform feature.** Pin exact Artifact, Cell, Capability, Recipe, implementation, runtime and configuration versions.
6. **Validation is independent.** Successful execution does not mean an output is spatially correct, methodologically suitable, licensed or safe.
7. **Open interfaces, replaceable infrastructure.** The platform must not make customer workflows dependent on one cloud, GIS engine, database or model provider.
8. **Human authority remains explicit.** AI can help interpret intent and propose workflows; users review and approve plans and consequential outputs.
9. **Cost and resource use are visible.** Every run declares limits and reports resource use where the runtime can measure it.
10. **Products stay independent.** RouteTool, SiteSelector and future Tessellatum products consume Foundry through versioned APIs/SDKs; they own their customer experience.

## 3. Who it serves

### Primary users
- Spatial developers building data products, APIs and applications.
- Geospatial analysts who need repeatable, inspectable workflows.
- Data and platform engineers operating spatial pipelines.
- Research and institutional teams that need provenance, quality evidence and reproducible analysis.

### Secondary users
- Product teams embedding spatial capabilities into customer-facing applications.
- Data providers and specialist implementation partners.
- Organisations commissioning spatial workflows and services.

### Jobs to be done
- Turn files, databases, APIs, imagery and documents into governed spatial Artifacts.
- Discover an operation with explicit input/output semantics.
- Compose operations into a reusable workflow.
- Run a workflow in an isolated, compatible environment.
- Inspect validation, provenance, resource use, lineage and uncertainty.
- Promote a tested workflow into an API or application service.
- Reuse a known-good workflow without rebuilding it for every project.
- Compare versions and safely roll back a deployed workflow.

## 4. The platform model

Foundry has two complementary surfaces.

### A. Developer platform
The web console, CLI, API and SDK provide:
- Projects and workspaces.
- Artifact and data-source management.
- Capability and implementation discovery.
- Geo-Cell authoring and versioning.
- Recipe/workflow composition.
- Preview and test runs.
- Validation and review.
- Deployments and endpoint management.
- Logs, traces, metrics and run history.
- Secrets, access policies, quotas and usage.
- Documentation and, later, distribution through Foundry Exchange.

### B. Spatial intelligence substrate
The underlying system provides:
- Spatial data ingestion and metadata extraction.
- Evidence and provenance.
- Spatial entity and relationship models.
- Engine-independent capability contracts.
- Replaceable execution workers.
- Deterministic and conditionally deterministic computation.
- Independent output and methodological critique.
- Workflow planning and orchestration.
- Versioned outputs and accumulated knowledge.

The developer platform is the product experience. The intelligence substrate is the machinery behind it.

## 5. Vercel analogy translated to spatial development

| Web platform concept | Foundry equivalent | Foundry responsibility |
|---|---|---|
| Git repository / source | Artifact, Capability, Geo-Cell, Recipe definitions | Versioned inputs and workflow source |
| Project | Foundry Project | Environment, resources, access and domain context |
| Build | Validate + resolve dependencies + prepare runtime | Prove the workflow can be executed |
| Preview deployment | Preview Run / Preview Environment | Test a pinned workflow against selected Artifacts |
| Deployment | Published Workflow Deployment | Promote an immutable Recipe and runtime as a service |
| Domain / URL | Deployment endpoint | Stable API interface for consuming applications |
| Edge / serverless function | Capability runner / execution worker | Execute spatial operations near appropriate data |
| Build logs | Run events and execution logs | Explain what happened and where it failed |
| Observability | Run traces, validation, resource and service metrics | Operate workflows with evidence |
| Rollback | Deployment revision rollback | Restore a previous immutable release |
| Templates | Workflow templates and starter projects | Reuse known-good patterns |
| Marketplace | Foundry Exchange (future) | Discover and distribute validated capabilities and Recipes |

The analogy is about the developer lifecycle, not copying Vercel's implementation or forcing all compute onto Vercel.

## 6. Core domain model

The existing canonical model remains authoritative:

- **Artifact:** immutable, versioned data object or reference to managed data.
- **Capability:** versioned, engine-independent operation contract.
- **Implementation:** replaceable engine-specific realization admitted through conformance.
- **Geo-Cell:** declarative, versioned instance of a Capability with explicit bindings and parameters.
- **Recipe:** immutable, versioned DAG composing Geo-Cells.
- **Run:** immutable execution attempt with exact inputs, versions, runtime, outputs and events.
- **Validation Report:** evidence object describing checks, findings and what was not assessed.

Platform-level records are added around, not inside, these primitives:

- **Workspace:** tenant boundary for identity, membership and policy.
- **Project:** named environment for a spatial product, workflow or domain.
- **Environment:** isolated configuration such as development, preview and production.
- **Deployment:** immutable release binding a Recipe version, dependency lock, runtime, endpoint contract and policy.
- **Endpoint:** stable interface to a Deployment.
- **Secret Reference:** controlled pointer to a credential; never the secret value in a Recipe or Artifact.
- **Usage Record:** metered resource consumption linked to a Run or Deployment.
- **Event:** auditable state transition or operational event.

Do not add pricing, seller metadata or marketplace listings to Recipe or Capability contracts.

## 7. Main user journeys

### Journey 1 — Create a spatial project
1. Create a Project inside a Workspace.
2. Choose a starter template or empty project.
3. Set purpose, spatial extent, default CRS, data classification and resource policy.
4. Connect an Artifact or permitted data source.
5. Invite collaborators only when Workspace policy permits.

### Journey 2 — Build a workflow
1. Select source Artifacts.
2. Discover compatible Capabilities and implementations.
3. Create Geo-Cells with explicit parameters and port bindings.
4. Compose a Recipe DAG.
5. Validate schema, references, graph, spatial metadata, rights declarations and policy.
6. Save a new immutable Recipe version.

### Journey 3 — Preview and test
1. Select a Recipe version and exact input Artifact versions.
2. Choose a preview environment and resource ceiling.
3. Resolve compatible implementations and runtime image.
4. Execute a preview Run.
5. Inspect each node's events, outputs, validation reports, provenance and resource use.
6. Adjust the workflow and create a new version; never rewrite the previous Run.

### Journey 4 — Deploy
1. Select a verified Recipe version and validation policy.
2. Define endpoint contract, authentication, allowed inputs, quotas and region.
3. Build a deployment package with immutable dependency references.
4. Run deployment acceptance tests.
5. Promote to a stable endpoint.
6. Record deployment revision and allow rollback to an earlier revision.

### Journey 5 — Operate
1. Inspect endpoint health and recent Runs.
2. Review latency, failures, queue depth, resource consumption and validation outcomes.
3. Compare current and prior deployment revisions.
4. Roll back or publish a new version.
5. Export audit and provenance evidence.

### Journey 6 — Reuse and distribute
1. Package a Recipe and its exact dependencies as a Workflow Distribution Package.
2. Validate the package independently.
3. Share privately or publish to Foundry Exchange only when rights and publisher identity are established.
4. Import into another Workspace without silently substituting dependencies.

## 8. Product navigation

The intended console structure is:

- **Home:** project activity, recent deployments, runs, alerts and next actions.
- **Projects:** spatial applications and environments.
- **Data:** Artifacts, sources, schemas, metadata, provenance and access.
- **Build:** Capabilities, implementations, Geo-Cells and Recipes.
- **Runs:** preview and production execution history.
- **Deployments:** published workflow services, endpoints, revisions and rollback.
- **Observability:** logs, traces, metrics, validation and resource usage.
- **Developer:** API keys, SDKs, CLI, webhooks and documentation.
- **Exchange:** future discovery and distribution; hidden until operational.

The current Route Intelligence workflow lives as a domain project within this platform, not as the whole platform.

## 9. Trust and product quality

Every surfaced result must distinguish:
- schema-valid from semantically valid;
- executable from independently validated;
- geometric proximity from real-world connectivity;
- a declared licence from verified permission;
- source freshness from source authority;
- a warning from a failure;
- not assessed from passed;
- preview from deployed production service.

No opaque universal quality score. Report operation-specific evidence and unassessed dimensions.

## 10. Commercial model (future, not enabled)

Potential value units:
- execution and compute consumption;
- managed Artifact storage and transfer;
- deployed endpoint capacity and requests;
- private collaboration and governance;
- premium validated workflow packages;
- specialist capabilities and domain solutions.

Do not implement billing or quotas as commercial entitlements until usage is measured, costs are understood and a real customer use case exists. Internal owner use remains distinct from multi-tenant customer operation.

## 11. Explicit non-goals

- Replacing QGIS, ArcGIS, PostGIS, GDAL, Rasterio, Shapely or other specialist engines.
- Building every geospatial algorithm in-house.
- Running arbitrary customer code in a privileged environment.
- Treating every data upload as permission to redistribute or process it.
- Launching a marketplace before validation, rights and publisher governance exist.
- Building a generic autonomous agent that bypasses explicit workflows.
- Forcing all workloads into one cloud provider.
- Treating Route Intelligence or Gazette reconstruction as the universal product.

## 12. Product acceptance criteria

Foundry earns the description "spatial developer platform" when a developer can:
1. Create an isolated Project.
2. register or select versioned Artifacts and Capabilities;
3. compose a versioned Recipe from Geo-Cells;
4. validate the Recipe and all pinned dependencies;
5. execute a Preview Run in a policy-controlled worker;
6. inspect per-step logs, outputs, validation evidence and lineage;
7. promote that exact tested revision to a Deployment;
8. call a stable authenticated endpoint from an external application;
9. observe service health, failures, resource use and validation;
10. roll back without mutating prior Runs or Artifacts.

These criteria define the platform target. The implementation status is tracked separately in PROJECT_STATUS.md.
