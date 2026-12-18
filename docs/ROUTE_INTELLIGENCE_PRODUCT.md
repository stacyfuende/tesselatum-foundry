# Route Intelligence — First Foundry Application

**Product:** Tessellatum Route Intelligence  
**Status:** Product direction; module statuses below are explicit.  
**Platform relationship:** Route Intelligence is the first domain application built on Tessellatum Foundry. Its route-specific workflows use shared Foundry artifacts, capabilities, computations, executions and workflows. It is not the definition or limit of the Foundry platform. See `FOUNDRY_PLATFORM_VISION_2027.md`.

## Product definition

Route Intelligence turns fragmented route information into a traceable, reviewable picture of a transport network. It brings together route datasets, written descriptions, stop observations, street-network evidence and spatial analysis. It helps users reconstruct what a network is, assess what is known, measure how it works and compare proposed changes.

**Product promise:** Understand the network. Trace the evidence. Analyse what it does. Test what could change.

## Core workflow

1. **Collect** — import route datasets, stop observations, operator records, gazettes, maps and other permitted sources.
2. **Reconstruct** — extract route descriptions, resolve place references, match candidate alignments to a current street network and preserve alternatives.
3. **Validate** — assess geometry, topology, route continuity, stop alignment, source authority, freshness and uncertainty. Distinguish failed checks from unassessed dimensions.
4. **Analyse** — measure route structure, connectivity, overlap, corridor coverage, access, gaps and interchange opportunities using declared methods.
5. **Compare** — create baseline and proposed network versions, model changes and compare outcomes against explicit assumptions.
6. **Publish** — produce reviewable maps, datasets, reports and, later, versioned endpoints for downstream applications.

## Main application areas

| Area | Responsibility | Status in current app |
|---|---|---|
| Overview | Network workspace, recent analyses and module status | Partial — shell and run history |
| Routes | Import route geometry and run current baseline analysis | Available — GeoJSON and RouteTool JSON upload, subject to runtime configuration |
| Stops | Stop inventory, deduplication, route associations and location confidence | Planned |
| Corridors | Street-segment matching, shared corridors and route overlap | Planned |
| Evidence | Source register, authority, dates, claims, conflicts and provenance | Planned |
| Reconstruction | Gazette/document parsing, place resolution and candidate route alignment | Planned |
| Analyses | Network coverage, connectivity, accessibility, gaps and interchange measures | Planned |
| Scenarios | Versioned proposed changes and comparable impact assessment | Planned |
| Runs | Immutable execution history and saved reports | Partial — stored baseline reports |
| Data | Private source inputs and generated report inventory | Partial — basic storage listing |

## Data model

- **Route:** a versioned service path with direction, validity period, source and geometry.
- **Stop:** an observed or authoritative boarding location, with identifiers, position, source and confidence.
- **Route-stop relationship:** an explicit ordered association, not merely a point near a line.
- **Corridor:** a group of matched street-network segments shared by one or more routes.
- **Evidence source:** a document, dataset, URL, map, survey or observation with provenance and rights metadata.
- **Reconstruction candidate:** a proposed route alignment linked to its source text, waypoint sequence, network matches, alternatives and reviewer decision.
- **Network version:** a reproducible snapshot of routes, stops, corridors and source references.
- **Analysis run:** an immutable execution record with inputs, methods, parameters, outputs, validation and limitations.
- **Scenario:** a versioned set of proposed network changes evaluated against a named baseline.

## Trust rules

- Never present a candidate reconstruction as an authoritative route until reviewed and approved.
- Preserve the original source and extracted text alongside interpreted geometry.
- Separate observed facts, inferred matches, computed measures and human decisions.
- A line near a road is not proof that a vehicle uses that road.
- A stop point near a route is not proof of service or boarding access.
- Keep date, direction, operating period, source authority and confidence visible.
- Report what was not assessed; do not replace missing evidence with a universal quality score.
- Keep network versions and analysis runs reproducible.

## Current implementation boundary

The current app has an owner-only workspace, private storage, GeoJSON/RouteTool JSON upload, a route-network baseline execution path and saved JSON reports. The runtime health endpoint reports whether a sandbox snapshot is configured. The interface must show the runtime as unavailable when it is not configured; it must not simulate successful analysis.

Stops, corridors, evidence ingestion, gazette reconstruction, advanced network analyses, scenario comparison, maps and publishing are planned modules. Their UI placeholders describe intended purpose, inputs, outputs and dependencies; they do not claim to execute those functions.

## Build sequence

1. Stabilise and verify the current route baseline, upload and report lifecycle.
2. Build a source/evidence register and route dataset inventory.
3. Implement document-based route reconstruction with human review and traceable street-network matching.
4. Build canonical route and stop inventories with provenance and versioning.
5. Add corridor matching and network quality validation.
6. Add reproducible network measures and coverage analysis.
7. Add baseline snapshots, scenario editing and impact comparison.
8. Add shareable reports and authenticated service endpoints only after validation and access controls are in place.

## Product boundary

Route Intelligence is a focused transport-network application built on Tessellatum Foundry foundations. It is not a generic GIS replacement, a route planner for individual passengers, a live vehicle-tracking system, or a claim that every transport dataset is authoritative. The application should answer network questions with evidence and methods that can be inspected.