# Nairobi two-route pilot

This pilot exercises Foundry's GeoJSON graph preparation and candidate sequencing against two real historical Nairobi transit routes. It is deliberately bounded and does **not** call the provider routing API.

## Data sources and age

- **Street network:** TUMI, *Geodata layers, Nairobi, Kenya, 2025*. The street layer is an OpenStreetMap extraction from 9–16 April 2025, supplied in WGS84 under ODbL 1.0. Download the dataset archive from the [TDC dataset page](https://portal.transport-data.org/@tumi/geodata-nairobi-kenya) and extract `Streets/street_edges.geojson`.
- **Route/stop references:** [DigitalMatatus GTFS, Mobility Database feed mdb-1815](https://mobilitydatabase.org/feeds/gtfs/mdb-1815), with service dates 1 January 2019–31 December 2020. This is historical evidence, not a current route or timetable source. The [Digital Matatus project](https://www.digitalmatatus.com/post20.html) describes its 2019 data collection and verification.

Retain the source archives, download date, original filenames, licence and attribution alongside the output. Do not describe the resulting candidates as current operating routes.

## Run

From the repository root, after downloading the two source datasets:

```bash
python -m pip install -e '.[shapely]'
python scripts/prepare_nairobi_two_route_pilot.py \
  --gtfs /path/to/GTFS.zip \
  --street-edges /path/to/street_edges.geojson \
  --out artifacts/nairobi-two-route-pilot
```

The script deterministically selects two routes with the most stop visits in their longest shaped representative trip. Each route is prepared separately using nearby TUMI street edges intersecting a 300 m corridor around the historical GTFS shape. It fails rather than silently dropping features when the Foundry importer limits are exceeded.

## API budget

- External routing-provider calls: **0**
- Foundry HTTP API calls: **0**
- Network graph preparation: local Python function
- Candidate sequencing: local Python function
- Output: two prepared directed stop graphs, two candidate sequences and one provenance/diagnostics manifest

No call to `/v1/network/routes` is made. Only after reviewing the graph and candidate outputs should we consider a single, explicitly approved provider-routing request per selected route to obtain provider geometry and leg metrics. That later step is optional and is not part of this pilot.

## Review gates

For each route, inspect:

1. Stop snap distances and any stop beyond the 100 m tolerance.
2. Unreachable directed stop pairs and graph connectivity.
3. Source feature lineage and one-way encoding warnings.
4. Candidate status, ordered stop IDs and distance cost.
5. Whether the historical GTFS stop and shape locations still correspond to the current street network.

A 300 m corridor is only a spatial filter. Source street features are retained whole, so inspect their extent. Unknown one-way encodings are flagged in the manifest but treated as bidirectional for exploratory graph preparation. Do not use the candidate as an operational route until road access, carriageway side, legal restrictions, transfers, current service, demand and capacity are independently checked.
