# Tessellatum Product Estate Architecture

**Status:** Current product-boundary decision  
**Last reviewed:** 20 December 2026  
**Purpose:** Keep Tessellatum's products, shared infrastructure and authority assets distinct without multiplying platform businesses.

## 1. Governing direction

Tessellatum's direction is **unified infrastructure for spatial data**. The company builds reusable spatial data and computation capabilities, applies them to consequential customer problems, and distributes the resulting products, intelligence and services through clear commercial channels.

A repository, product name or architecture proposal is not a business in its own right. Each asset must have a distinct role, an owner, an evidence threshold and a reason to exist.

## 2. Current estate

### Tessellatum Core — private shared backend

Core provides selected shared application infrastructure: authentication, permissions, Postgres/PostGIS, storage and data services. It is not a customer-facing product or a second spatial execution engine.

- Keep customer/product data and internal operations appropriately separated.
- Keep privileged credentials server-side.
- Treat live schema and migration history as authoritative until reconciled with repository state.
- Do not apply speculative or conflicting migrations.
- Add shared services only when at least two real consumers justify centralisation.

### Tessellatum Foundry — spatial computation infrastructure

Foundry owns reusable spatial computation and execution:
- Versioned, engine-independent Capability contracts.
- Implementations admitted through conformance.
- Declarative Geo-Cells and versioned Recipes.
- Runs, immutable Artifacts and execution lineage.
- Independent Validation Reports, provenance and methodological evidence.
- Local and remote execution boundaries, with tenant-safe authenticated service access only when verified.

Foundry is not a general-purpose GIS desktop, a standalone route-planning product, a general AI agent platform or a complete hosted spatial developer cloud. Data acquisition, domain intelligence, customer workflows and commercial packaging belong in the relevant product.

### RouteTool — customer-facing route-planning and network-intelligence workspace

RouteTool owns the user-facing route workflow: route planning, stop editing, saved plans, network inspection, comparison and useful exports. It should evolve from a basic route editor toward a focused professional workspace where each added capability improves a real planning decision.

Foundry supplies reusable network computation and validation through a narrow authenticated service boundary. RouteTool must not reimplement Foundry contracts or expose provider credentials in the browser.

RouteTool is not a generic GIS application or a spatial developer deployment platform. Changes to pricing, entitlements, free limits, billing or payment flows require explicit commercial and production review.

### Route Intelligence — first applied workflow

Route Intelligence is the first near-term applied workflow across Foundry and RouteTool, not a separate generic platform. Its purpose is to answer a defined route/network question using rights-cleared data, explicit source provenance, reproducible analysis, independent validation and a decision-ready output.

Potential methods include network topology, route/stop relationships, connectivity, coverage, accessibility, service gaps and change analysis—but each must be supported by suitable data and a specific decision. GTFS schedules do not prove observed service; network connectivity does not prove accessibility or service quality.

### Tessellatum Intelligence — market authority and intelligence channel

Tessellatum Intelligence is the independent research, intelligence and distribution channel. It develops evidence-led understanding of spatial, Earth-observation, infrastructure and related markets. It is not a disguised product advertisement or an RSS reader.

Core may host selected data and scheduled services, but editorial judgement, evidence standards, publication and subscriber experience remain distinct responsibilities.

### Spatial Methods — technical knowledge and research

Spatial Methods is a technical knowledge and research asset: algorithms, reproducible recipes, spatial data collection, theoretical foundations, practical experiments and learning pathways. It compounds technical authority and capability. It is not a competing compute platform or a marketplace.

### Site Intelligence — conditional vertical

Site Intelligence remains a possible customer-facing vertical for location and spatial decision support. It does not receive a dedicated platform build until a named buyer, costly decision, rights-cleared data supply, repeatable method, paid validation and viable delivery economics exist.

## 3. Deferred or retired directions

| Direction | Current disposition |
|---|---|
| Spatial Worlds as a Service / fictional world marketplace | Retired as governing product thesis |
| Procedural synthetic-world generation | Research option only |
| General-purpose world simulation platform | Deferred; methods may be reused for a concrete decision |
| Foundry Exchange / spatial capability marketplace | Deferred until rights-cleared supply, buyers, liquidity and transaction economics exist |
| Generic spatial developer control plane | Deferred until multiple external consumers and paid demand justify it |
| Broad autonomous agent layer | Deferred; deterministic, inspectable execution remains the foundation |
| Standalone SiteSelector/GSSE as a universal intelligence platform | Not a current estate component; validate a specific buyer and workflow before revival |
| Tessellatum World | No active implementation; repository was empty at review |

## 4. Product-to-infrastructure relationship

`Customer decision → product workflow → permitted data and evidence → Foundry computation → independent validation → decision-ready output → learning and reusable capability`

Core supports application identity, permissions and data persistence where appropriate. Foundry provides computation and reproducibility. Products own their user experience, customer relationship, pricing and support. Intelligence and research assets create authority and distribution.

Do not centralise a function merely because it appears in multiple architecture documents. Centralise when reuse is real, the interface is stable, an owner exists and the operating cost is justified.

## 5. Investment gates

Before a new product, platform or major capability receives material investment, document:
1. Named buyer and user.
2. Costly or consequential problem.
3. Existing alternatives and why they are inadequate.
4. Evidence of urgency, budget and procurement/payment route.
5. Specific deliverable and acceptance criteria.
6. Rights-cleared data and IP position.
7. Reusable advantage and integration boundary.
8. Delivery, support and security obligations.
9. Total and recurring cost, price hypothesis and contribution margin.
10. Success, pause and retirement conditions.

## 6. Evidence and status

- **Implemented** means code and tests exist on the referenced branch.
- **CI verified** means required checks passed on the exact current head SHA.
- **Staging verified** means the integrated workflow was exercised in a non-production environment.
- **Production** means deployed, monitored and supported for its stated scope.
- **Commercially validated** means a paying customer or binding commercial commitment exists.

Never infer production readiness from a passing unit test, a deployed endpoint from a healthy service status, or customer demand from a prototype.

## 7. Legacy source

The previous proposal named Microproducts, SiteSelector/GSSE, Foundry Exchange and Aurora Sighting as parts of a broader estate. That proposal is preserved at `docs/archive/PRODUCT_ESTATE_ARCHITECTURE_2026-11-11.md` for historical context. It is not the current product map.
