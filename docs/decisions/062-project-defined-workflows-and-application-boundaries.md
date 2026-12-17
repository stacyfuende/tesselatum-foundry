# ADR-062: Project-defined workflows and application boundaries

- Status: Proposed
- Date: 2026-12-13
- Decision owners: Tessellatum Foundry

## Context

Foundry is intended to become reusable spatial infrastructure, not a single-purpose Gazette application. The Gazette route-reconstruction work is a Tessellatum project and an early proving ground for the platform. Other organisations and projects may begin with different data, problems, existing systems, operating practices and user roles.

The platform must therefore avoid treating one pilot's inputs, stages, vocabulary, screens or assumptions as universal product concepts. At the same time, project-specific experiences must not reimplement durable execution, capability contracts, artifact lineage, tenant isolation or other shared infrastructure.

The existing domain model already separates Artifact, Capability, Geo-Cell, Run and Recipe. Existing tenant/project scoping supplies an authorization boundary for persisted resources. This decision clarifies how projects and applications use those primitives; it does not replace them with a second workflow or computation model.

## Decision

### 1. Platform responsibilities

Foundry owns reusable, application-neutral infrastructure:

- versioned Artifact storage and provenance;
- versioned Capability contracts and implementation conformance;
- Geo-Cell and Recipe definitions;
- durable Run and Job execution, retries, checkpoints and events;
- spatial processing, validation and evidence contracts;
- tenant/project isolation, authorization hooks and audit history;
- APIs and integration contracts for applications and workers.

A platform capability must describe reusable operation semantics. It must not encode Gazette-specific stage names, legal interpretations, transport authority policy or a particular application's navigation and screen layout unless those are explicitly part of a separately versioned domain capability.

### 2. Project responsibilities

A project is a tenant-scoped working context for a particular objective. It may define or select:

- its problem statement, terminology and success criteria;
- its input sources, data catalogue and project metadata;
- the capabilities and versioned Recipes it uses;
- project-specific workflow composition, review gates and acceptance criteria;
- participants, roles and project policy within the platform authorization boundary;
- output collections, reports and delivery conventions.

Projects may start from documents, databases, existing spatial datasets, APIs, observations, sensor streams or other supported inputs. No single input type or starter workflow is mandatory.

Project configuration must reference versioned platform contracts rather than silently redefining their semantics. Project-specific rules must be explicit, inspectable and versioned where they affect reproducibility or decisions.

### 3. Application responsibilities

An application owns its user experience and task-specific interaction model. It may serve one project or many projects, and one project may be accessed through more than one application or integration.

Applications use Foundry APIs and capabilities. They must not bypass tenant/project authorization, write directly into internal persistence, expose service credentials to browsers, or duplicate platform execution logic.

A project-specific application may contain domain logic and screens that are not appropriate for the general Foundry workspace. This is expected, not an architectural exception.

### 4. Gazette as a proving project, not a platform template

The Gazette route-reconstruction workflow remains a project-specific application and workflow. Its Gazette interpretation, route stages, source acquisition policy, candidate review, legal-source caveats and operator journey are not mandatory Foundry concepts.

The Gazette project should demonstrate that reusable capabilities and infrastructure can support a demanding real workflow. Capabilities proven there should be extracted only when their semantics are genuinely reusable and can be expressed through independent contracts and conformance tests.

### 5. Foundry workspace and integration surfaces

The Foundry workspace should expose platform-level concepts: projects, Artifacts, Capabilities, Recipes, Jobs/Runs, validation evidence, provenance and access context.

It may offer optional project starters and reusable workflow templates, but templates are examples and accelerators, not required product paths. A project can compose its own workflow or integrate an existing application through documented APIs.

The developer surface should expose capability contracts, schemas, execution and artifact APIs, authentication requirements, versioning and conformance information. Application-specific interfaces remain independently designed.

## Consequences

- Foundry can support projects whose starting points and user experiences differ substantially.
- The Gazette application can evolve around its actual operators without imposing its interface on every Foundry user.
- RouteTool can consume reusable Foundry capabilities while retaining its own product experience and customer journey.
- The platform workspace and developer interface can be designed independently of any one pilot.
- Project-specific workflows need explicit versioning, provenance and authorization integration.
- Capability extraction requires evidence of reuse and stable semantics; not every Gazette stage should become a generic Capability.
- The first platform demonstration must show both reusable infrastructure and at least one real application using it.

## Non-goals

- This decision does not prescribe a universal project wizard or generic workflow builder.
- It does not require every project to use the Gazette workflow or any other starter.
- It does not make Foundry a GIS desktop replacement.
- It does not authorize production deployment, identity-provider selection, paid infrastructure or migration of existing application data.
- It does not change the existing five-concept domain model or tenant/project persistence contracts.

## Acceptance criteria

1. A project can be described without Gazette-specific required fields or stages.
2. Project workflows reference versioned Capabilities and Recipes and retain project-specific rules explicitly.
3. An application can use Foundry execution and Artifact APIs without exposing internal service credentials to its browser.
4. The Foundry workspace presents platform resources rather than embedding the Gazette operator interface as its universal home.
5. RouteTool can integrate a reusable capability without adopting the Gazette workflow.
6. A second, materially different project can be modelled without changing the platform's core domain concepts.
