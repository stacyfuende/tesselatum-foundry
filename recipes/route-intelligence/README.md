# Route Intelligence: GTFS Network Structure Audit

**Recipe ID:** FND-RI-001  
**Status:** prototype; synthetic fixture tests and full CI passed on 20 December 2026; rights-cleared real-feed and buyer validation remain pending before customer use  
**Purpose:** turn a rights-cleared GTFS feed into an inspectable first-pass view of route connectivity, shared stops, network concentration and scheduled service supply.

## Buyer job

A public transport authority, mobility consultancy or transit-data team needs to understand how a published route network is structured before redesign, service planning, data remediation or a deeper accessibility study.

## Run

Requires Python 3.10+; no third-party packages.

```bash
python route_intelligence.py path/to/gtfs.zip --date 2026-12-19 --out audit-output
```

Outputs:
- `summary.json`: feed coverage, active trips, route-graph components, exact input ZIP SHA-256/size/file inventory and explicit limitations.
- `routes.csv`: route stop counts, shared-stop counts, intersecting routes and scheduled trip counts on the selected date.
- `stops.csv`: stop route-degree and route membership, useful for inspecting interchange candidates.

## Input integrity and reproducibility

Before calculating metrics, the workflow rejects duplicate ZIP member names, duplicate or missing route, trip and stop identifiers; trips referencing unknown routes; and stop-time rows referencing unknown trips or stops. This prevents broken foreign-key relationships from being silently dropped and understating the network. The summary records the exact ZIP byte size, SHA-256 checksum and root-level GTFS text-file inventory so a result can be tied to its precise input archive. The checksum identifies bytes; it does not establish source ownership, licensing or permission. Preserve those records separately with the feed date and applicable terms.

## How the workflow reasons

1. Reads GTFS routes, trips, stop_times, stops and optional calendar/calendar_dates.
2. Resolves services active on the requested date, including calendar exceptions.
3. Builds a bipartite route-stop relationship from active trip stop-times.
4. Builds a route-intersection graph where routes share an exact stop_id.
5. Finds connected components and identifies routes with no shared-stop links.
6. Ranks stops by the number of distinct routes using them.
7. Exposes raw CSV outputs so a planner can inspect and challenge the result.

## Decision boundary

This is a network-structure diagnostic, not a service-quality score or a complete route-planning recommendation. GTFS schedule counts are scheduled supply, not actual delivered service. Exact stop IDs can miss nearby physical interchanges. It does not calculate walking access, road connectivity, travel times, fares, capacity, reliability, demand, equity or passenger outcomes. Do not label a high-degree stop an effective interchange without field, timetable and pedestrian-access checks.

For accessibility or coverage decisions, combine with a licensed pedestrian/road network, validated stop coordinates, service calendars, timetable or real-time operations data, and an explicitly documented analysis method. Publish data dates, licenses, coordinate reference systems, missingness and uncertainty with every customer report.

## Customer-facing delivery

A paid engagement can add a reviewed map, exception register, spatial proximity checks, route overlap analysis, time-of-day service patterns and a decision workshop. Those extensions are separate scope and must not be implied by this script.

## Data and licensing

Use only feeds the customer owns or is authorized to process, or public feeds whose terms permit the intended use. Preserve attribution and license notices. This tool does not redistribute source GTFS data.

## Validation

See `test_route_intelligence.py`. Synthetic fixtures test shared-stop graph construction, date-based service selection, disconnected components, primary/foreign-key integrity, exact input identity and missing required files. No real city feed or operational performance claim is bundled.
