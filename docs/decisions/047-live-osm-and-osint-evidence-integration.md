# ADR-047: Live OpenStreetMap and OSINT evidence integration

- Status: Accepted for implementation on the Gazette reconstruction feature branch
- Date: 2026-12-12
- Decision owners: Tessellatum Foundry
- Scope: Source acquisition, evidence provenance, spatial intelligence and change detection

## Context

Foundry must work with changing real-world conditions. A static third-party OSM export is useful for reproducibility, but should not be the default source for current network state. The April 2025 TUMI Nairobi extract is a dated derivative of OSM and cannot represent the current OSM database.

Foundry's ambition also extends beyond geometry processing. Spatial decisions often depend on evidence distributed across public notices, government datasets, procurement records, planning documents, news, imagery, public transport feeds, environmental observations and volunteered geographic information. These sources have different update cycles, authority, licences, uncertainty and spatial precision.

A collection of links or feeds is not intelligence. Foundry needs to preserve source material, extract observations, associate them with entities and places, assess corroboration and contradiction, and expose the resulting evidence to explicit analytical workflows.

## Decision

Foundry will treat source acquisition and evidence assessment as first-class infrastructure alongside Capabilities, Geo-Cells, Runs, Artifacts and Recipes.

### 1. Current OSM is the default for current network context

Use current OpenStreetMap data through a provider abstraction:

- **Small, selective reads:** Overpass API queries for a bounded area and explicit tags. Use this for targeted investigations and small refreshes, not repeated broad extraction.
- **Area extracts:** daily regional PBF extracts (for example, Geofabrik Kenya) for reproducible bulk ingestion and local processing.
- **Incremental updates:** consume provider-supported replication diffs where a maintained local mirror is justified by workload. Apply diffs to a pinned base state and retain sequence/timestamp checkpoints.
- **Historical reconstruction:** use dated snapshots or OSM full-history sources only when the question requires a past state. Never substitute current OSM for historical evidence.

Do not bulk-download through the core OSM editing API. Respect the usage policies and capacity of public Overpass instances. Use a configurable provider endpoint, descriptive User-Agent, request timeouts, bounded query size, caching, backoff and concurrency limits. Do not treat a public community endpoint as a guaranteed production dependency.

### 2. Every acquisition is a versioned source observation

Every source fetch must produce an immutable acquisition record containing, where available:

- source/provider ID and canonical URL;
- acquisition method and query/area-of-interest;
- retrieval timestamp and source publication/update timestamp;
- source object/version/replication sequence;
- content type, byte size and cryptographic checksum;
- licence, attribution and usage restrictions;
- parser/collector version and parameters;
- coverage and known omissions;
- integrity and validation findings.

Retain raw source bytes or an immutable source reference where rights permit. Derived data must link to the exact acquisition record and transformation Run. Refreshing a source creates a new version; it never overwrites the previous observation.

### 3. OSINT is an evidence pipeline, not an unstructured scraper

The OSINT layer will be source-neutral and question-led. It will support these source families through replaceable collectors:

- official records: gazettes, laws, plans, budgets, tenders, procurement, public registers and institutional publications;
- geospatial: OSM, authoritative GIS, satellite imagery, elevation, land cover and volunteered geographic data;
- transport and infrastructure: GTFS, service alerts, road works, ports, rail, aviation and maritime data where access and terms permit;
- environment and hazards: weather, floods, fires, air quality, drought and earth observation;
- public web and media: news, research, reports, archives and public statements;
- public technical signals: domain/ASN/certificate records and openly available infrastructure metadata where relevant.

Collection must be scoped to a defined intelligence requirement, geography and time window. No indiscriminate personal-data collection, credential circumvention, private-group access, doxxing, or collection that violates source terms. Social content is a lead, not a fact by itself.

### 4. Separate source, observation, claim, entity and assessment

Do not collapse raw material into one generic "intelligence item". The conceptual model distinguishes:

- **Source:** the publisher, platform, dataset or sensor.
- **Acquisition:** a particular retrieval of a source at a known time.
- **Observation:** a directly extracted datum with its exact source location and time.
- **Claim:** a proposition that may be supported, contradicted or qualified by observations.
- **Entity/place:** the organization, asset, network, event or geographic feature to which an observation or claim refers.
- **Assessment:** an analyst or validated computational judgement with confidence, rationale, alternatives and review status.
- **Change event:** a detected difference between comparable observations or assessments.
- **Artifact:** immutable raw or derived content; **Run** records the process; **Recipe** composes repeatable analysis.

A claim must retain links to supporting and contradicting observations. A source's authority, proximity, recency and independence are separate dimensions; do not turn them into a falsely precise universal reliability score.

### 5. Spatially enable the evidence

Where evidence has a location or area, preserve:

- original geometry and CRS, if supplied;
- interpreted geometry separately from original geometry;
- spatial precision/scale and temporal validity;
- geocoding or geolocation method and uncertainty;
- entity/place match candidates and analyst decisions;
- the exact source observations used to create the spatial association.

A name match is not a location match. A geocoder result, social post, satellite interpretation or OSM feature must not become an approved anchor without an explicit confidence/review path appropriate to the task.

### 6. Change detection is a first-class workflow

Foundry should compare successive source observations and produce traceable changes such as:

- road geometry, tags, access and restriction changes;
- newly published, amended or revoked public notices;
- new or revised plans, tenders and funding opportunities;
- asset/service status changes;
- environmental and hazard changes;
- disagreement between sources or stale/withdrawn evidence.

Every change event must identify its before/after observations, comparison method, temporal coverage, and whether the change is observed, inferred or merely suspected. A changed OSM tag is a change in the OSM database, not automatically a verified real-world change.

## Initial implementation sequence

1. Implemented: current OSM acquisition adapter for bounded Overpass queries, with query/area, retrieval/source timestamps, checksums and licence. Immutable local Artifact archival now retains raw response, roads, restriction relations and acquisition manifest. Regional PBF ingestion remains outstanding.
2. Preserve the TUMI April 2025 extract only as a historical comparison source. Do not make it the current network baseline.
3. Extend road-network auditing to consume current OSM tags and relation data, retaining unknown access/direction/restrictions as unknown.
4. Implemented initial source-neutral evidence-record schema and immutable local store for source/acquisition/observation/claim/assessment/change-event records. Entity/place linking semantics, source-specific collectors, corroboration rules and external object storage remain outstanding.
5. Build the first vertical workflow around Gazette route reconstruction: Gazette text + current OSM + separately sourced terminal/landmark evidence + analyst-reviewed anchors + reproducible network reconstruction.
6. Add one change-detection workflow and one cross-source corroboration workflow before expanding into many collectors.

## Non-goals and safeguards

- No single universal "truth score" for sources or claims.
- No automatic approval of routes, access rights, place coordinates or legal status from OSM alone.
- No indiscriminate scraping or covert collection.
- No treating social media claims as verified facts.
- No silent replacement of historical source versions with current data.
- No full raw-data storage in GitHub or the Foundry application database. Large source artifacts belong in versioned object storage or an explicitly configured external store, with checksums and metadata in Foundry.
- No new always-on paid infrastructure until the use case, refresh frequency, data volume and first revenue justify it.

## Consequences

Foundry becomes an evidence-aware spatial computation platform rather than a collection of GIS kernels. It gains a clear route from source acquisition to observations, claims, spatial association, assessment, change detection and repeatable outputs. The cost is additional contracts and provenance discipline; this is intentional because evidence quality is part of the product, not optional documentation.

## References

- OpenStreetMap data access overview: https://wiki.openstreetmap.org/wiki/APIs
- OpenStreetMap extracts and replication options: https://wiki.openstreetmap.org/wiki/Extracts
- OpenStreetMap Foundation API usage policy: https://operations.osmfoundation.org/policies/api/
- OpenStreetMap Overpass API: https://wiki.openstreetmap.org/wiki/Overpass_API
