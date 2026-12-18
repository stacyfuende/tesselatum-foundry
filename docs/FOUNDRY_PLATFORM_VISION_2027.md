# Tessellatum Foundry — Platform Concept

**Product:** Tessellatum Foundry  
**North star:** Unified infrastructure for spatial data.  
**Planning horizon:** 2027 platform expansion.  
**First application:** Route Intelligence.

## 1. What Foundry is

Foundry is the reusable spatial infrastructure layer on which multiple geospatial products, applications and institutional workflows can be built. It is not itself a single route-analysis application, nor is it intended to become a generic GIS desktop replacement.

Foundry provides the common machinery required to turn spatial data and methods into reliable, repeatable, inspectable computation: storage, typed artifacts, reusable capabilities, computation definitions, execution, workflow composition, lineage, validation and service interfaces.

Route Intelligence is the first domain application built on these foundations. It exercises the platform with a concrete, demanding use case: reconstructing, validating, analysing and comparing transport networks. It must not define the limits of Foundry.

**Platform promise:** Bring spatial data, methods and execution together in reusable infrastructure.

## 2. Two product layers

### Foundry platform

The platform owns general-purpose primitives that should work across domains:

- **Projects and workspaces:** isolate work, configuration, permissions and resources.
- **Artifacts:** versioned inputs and outputs such as vector/raster datasets, tables, documents, models, tiles and reports, with metadata, provenance, lineage and storage references.
- **Capabilities:** reusable, versioned spatial operations with declared contracts, implementations, runtime requirements and conformance tests.
- **Computations:** declarative definitions that combine capabilities, parameters, input/output contracts and execution requirements into a runnable unit.
- **Executions:** isolated, observable runs with status, logs, resource use, retries, outputs and immutable lineage.
- **Workflows:** compositions of computations with dependencies, branching, parallelism, schedules and reusable templates.
- **Validation:** schema, geometry, CRS, topology, quality and domain-specific checks that produce explicit findings.
- **Runtime and resource management:** local/cloud execution adapters, queues, storage, caching, quotas and policy boundaries.
- **Interfaces:** authenticated APIs, events, SDKs and connectors through which applications and external systems can use Foundry.

These are platform concepts, not route-specific features. A capability such as reprojection or buffering should be reusable by mobility, environment, infrastructure, Earth observation and other future applications.

### Domain applications

Applications provide the user-facing workflows, domain models, decision logic and outputs for a particular problem. They use Foundry primitives rather than rebuilding storage, execution and lineage independently.

The first application is Route Intelligence. Future applications may cover Earth observation, environmental monitoring, infrastructure asset intelligence, spatial data operations, field programmes or other validated opportunities. These are possible 2027 directions, not commitments to ship every domain.

## 3. First application: Route Intelligence

Route Intelligence is a transport-network application built on Foundry. It combines route datasets, written descriptions, stop observations, street-network evidence and spatial analysis.

Its workflow is:

1. Collect route data, gazettes, maps, operator records and observations.
2. Reconstruct candidate route alignments from descriptions and spatial evidence.
3. Validate geometry, topology, route continuity, stop alignment and provenance.
4. Analyse network structure, connectivity, overlap, coverage and access.
5. Compare network versions and proposed changes.
6. Publish reviewable datasets, maps, reports and services.

Its routes, stops, corridors, evidence and scenarios are domain concepts. Its data storage, artifact versioning, computation execution, reusable capabilities and workflow engine belong to Foundry.

## 4. Product navigation

The application should make both layers visible without confusing them.

### Workspace
- Overview — platform status, recent activity and entry points.

### Route Intelligence
- Routes
- Network map
- Stops
- Corridors
- Evidence
- Reconstruction
- Analyses
- Scenarios

### Foundry Platform
- Artifacts
- Capabilities
- Computations
- Executions
- Workflows

Each unfinished module should have a clear planned state and explain its responsibility, inputs, outputs and dependencies. A placeholder is a roadmap surface, not a fake working feature. Never display invented data, simulated successful runs or misleading completion metrics.

## 5. Foundry object model

- **Project:** a bounded workspace for a product, programme or body of work.
- **Artifact:** a typed, versioned data object or generated output.
- **Capability:** a reusable operation with a stable contract and one or more implementations.
- **Computation:** a parameterised, executable definition built from capabilities.
- **Execution:** one concrete attempt to run a computation, with state and lineage.
- **Workflow:** a graph or sequence that composes computations into a larger process.
- **Runtime:** the environment and policy context in which an execution runs.
- **Application:** a domain-specific experience that uses platform primitives.
- **Service/API:** a controlled interface exposing selected capabilities or application outputs.

Keep the distinction explicit: a capability describes what can be done; a computation describes a configured job; an execution records what happened; a workflow coordinates multiple computations; an artifact is the data passed between them.

## 6. Design principles

- Build reusable infrastructure once; implement domain logic in applications.
- Keep large spatial data in appropriate object/database storage, not Git repositories.
- Make every output traceable to input artifacts, capability versions, parameters and execution.
- Treat CRS, units, geometry types, schemas and validity periods as explicit contracts.
- Separate raw source data, derived artifacts, interpretations and published products.
- Make execution portable across runtime providers where practical; avoid coupling the platform to one cloud.
- Keep compute, storage and network access policy explicit.
- Design for asynchronous, long-running spatial work rather than assuming every operation fits in a web request.
- Support human review where source evidence or algorithmic inference is uncertain.
- Make APIs and SDKs first-class so Foundry can power other Tessellatum products.
- Keep the interface compact and operational: status, action, inputs, outputs and logs before marketing copy.

## 7. 2027 capability horizons

These are platform workstreams to evaluate and sequence, not claims of current implementation.

1. **Artifact infrastructure:** metadata registry, versioning, object storage adapters, preview, lineage and access control.
2. **Spatial capability catalogue:** stable operation contracts, implementation registry, tests and compatibility.
3. **Computation model:** declarative jobs, parameters, validation, resource profiles and reproducible definitions.
4. **Execution infrastructure:** asynchronous workers, queueing, logs, retries, cancellation, quotas and observability.
5. **Workflow orchestration:** dependency graphs, parallel steps, conditional execution, schedules and reusable templates.
6. **Spatial data services:** PostGIS integration, raster/vector processing, tiling, indexing, transformations and service endpoints.
7. **Developer interfaces:** API, SDK, CLI, webhooks and integration patterns for external applications.
8. **Governance and collaboration:** project-level permissions, audit records, secrets, data policies and controlled sharing.
9. **Domain applications:** mature Route Intelligence and selectively add other applications that reuse the same foundations.

## 8. Current implementation boundary

The existing codebase already contains foundations for private artifacts/storage, a capability catalogue, a sequential workflow/recipe runner, isolated execution and saved run reports. The route-network baseline is the first domain workflow. Some components are partial or conformance-gated; they must not be represented as production-complete.

The current product UI should expose the platform primitives alongside Route Intelligence, with honest status labels. Planned modules describe intended architecture and work remaining. Runtime-dependent functions must show unavailable when their runtime is not configured.

## 9. What Foundry is not

- Not merely Route Intelligence under a different name.
- Not a monolithic GIS application that replaces every specialist tool.
- Not a cloud provider or a promise to build every compute engine from scratch.
- Not a catalogue of decorative features without working contracts and execution.
- Not a data lake that stores everything without provenance, structure or lifecycle.
- Not a single-cloud implementation whose core concepts cannot move elsewhere.

## 10. Decision test

A feature belongs in the Foundry platform when it is reusable across multiple applications and can be expressed as a stable platform primitive. A feature belongs in an application when it encodes a particular domain's entities, rules, workflows or decisions.

When uncertain, build the smallest reusable contract that supports a real application need. Do not generalise prematurely, but do not bury reusable infrastructure inside Route Intelligence either.
