#!/usr/bin/env python3
"""Build a reproducible GTFS route-network structure audit (stdlib only).

This measures scheduled GTFS structure, not real-world service quality, road
connectivity, accessibility, or passenger outcomes. Input is a local GTFS ZIP.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path


def rows(zf: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    """Read one optional GTFS CSV file from an archive."""
    try:
        with zf.open(name) as source:
            decoded = (line.decode("utf-8-sig") for line in source)
            return list(csv.DictReader(decoded))
    except KeyError:
        return []


def unique_index(
    records: list[dict[str, str]], key: str, filename: str
) -> dict[str, dict[str, str]]:
    """Build a primary-key index and reject missing or duplicate identifiers."""
    indexed: dict[str, dict[str, str]] = {}
    for line_number, record in enumerate(records, start=2):
        identifier = record.get(key, "").strip()
        if not identifier:
            raise ValueError(f"{filename} row {line_number} has no {key}")
        if identifier in indexed:
            raise ValueError(f"{filename} contains duplicate {key}: {identifier}")
        indexed[identifier] = record
    return indexed


def file_sha256(path: str | Path) -> str:
    """Hash the exact input archive without loading it into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def active_services(zf: zipfile.ZipFile, day: date) -> set[str]:
    """Resolve active GTFS service IDs, including date-specific exceptions."""
    key = day.strftime("%Y%m%d")
    active: set[str] = set()

    for record in rows(zf, "calendar.txt"):
        start = record.get("start_date", "")
        end = record.get("end_date", "")
        weekday = day.strftime("%A").lower()
        if (
            start
            and end
            and start <= key <= end
            and record.get(weekday) == "1"
        ):
            active.add(record["service_id"])

    for record in rows(zf, "calendar_dates.txt"):
        if record.get("date") != key:
            continue
        if record.get("exception_type") == "1":
            active.add(record["service_id"])
        elif record.get("exception_type") == "2":
            active.discard(record["service_id"])

    return active


def audit(path: str | Path, day: date) -> dict[str, object]:
    """Audit route connectivity and scheduled trip supply for one date."""
    with zipfile.ZipFile(path) as archive:
        member_names = [member.filename for member in archive.infolist()]
        if len(member_names) != len(set(member_names)):
            raise ValueError("GTFS archive contains duplicate member names")

        agencies = rows(archive, "agency.txt")
        routes = rows(archive, "routes.txt")
        trips = rows(archive, "trips.txt")
        stop_times = rows(archive, "stop_times.txt")
        stops = rows(archive, "stops.txt")

        if not routes or not trips or not stop_times:
            raise ValueError(
                "GTFS must include routes.txt, trips.txt and stop_times.txt"
            )

        # Reject broken primary/foreign-key relationships before calculating
        # graph metrics; silently dropping orphan rows would understate service.
        route_map = unique_index(routes, "route_id", "routes.txt")
        trip_map = unique_index(trips, "trip_id", "trips.txt")
        stop_map = unique_index(stops, "stop_id", "stops.txt")
        for trip_id, trip in trip_map.items():
            if not trip.get("route_id"):
                raise ValueError(f"trips.txt trip {trip_id} has no route_id")
            if trip["route_id"] not in route_map:
                raise ValueError(
                    f"trips.txt trip {trip_id} references unknown route_id "
                    f"{trip['route_id']}"
                )
            if not trip.get("service_id"):
                raise ValueError(f"trips.txt trip {trip_id} has no service_id")

        has_calendar = bool(
            rows(archive, "calendar.txt")
            or rows(archive, "calendar_dates.txt")
        )
        active = active_services(archive, day) if has_calendar else None

        trip_route: dict[str, str] = {}
        for trip_id, trip in trip_map.items():
            if active is None or trip.get("service_id") in active:
                trip_route[trip_id] = trip["route_id"]

        route_stops: defaultdict[str, set[str]] = defaultdict(set)
        stop_routes: defaultdict[str, set[str]] = defaultdict(set)
        trip_counts: Counter[str] = Counter()

        for trip_id, route_id in trip_route.items():
            trip_counts[route_id] += 1

        for line_number, stop_time in enumerate(stop_times, start=2):
            trip_id = stop_time.get("trip_id", "")
            stop_id = stop_time.get("stop_id", "")
            if trip_id not in trip_map:
                raise ValueError(
                    f"stop_times.txt row {line_number} references unknown trip_id {trip_id}"
                )
            if stop_id not in stop_map:
                raise ValueError(
                    f"stop_times.txt row {line_number} references unknown stop_id {stop_id}"
                )
            if trip_id not in trip_route:
                continue

            route_id = trip_route[trip_id]
            route_stops[route_id].add(stop_id)
            stop_routes[stop_id].add(route_id)

        valid_routes = set(route_map) & set(route_stops)

        # Two routes are adjacent when they share an exact GTFS stop_id.
        adjacency = {route_id: set() for route_id in valid_routes}
        for route_id in valid_routes:
            for stop_id in route_stops[route_id]:
                adjacency[route_id].update(
                    stop_routes[stop_id] & valid_routes
                )
            adjacency[route_id].discard(route_id)

        components: list[set[str]] = []
        unseen = set(valid_routes)
        while unseen:
            seed = unseen.pop()
            stack = [seed]
            component = {seed}

            while stack:
                current = stack.pop()
                for neighbour in adjacency[current] & unseen:
                    unseen.remove(neighbour)
                    component.add(neighbour)
                    stack.append(neighbour)

            components.append(component)

        components.sort(key=len, reverse=True)

        stop_names = {
            stop["stop_id"]: stop.get("stop_name", "")
            for stop in stops
        }
        stop_rows = [
            {
                "stop_id": stop_id,
                "stop_name": stop_names.get(stop_id, ""),
                "route_degree": len(route_ids & valid_routes),
                "routes": "|".join(sorted(route_ids & valid_routes)),
            }
            for stop_id, route_ids in stop_routes.items()
            if route_ids & valid_routes
        ]
        stop_rows.sort(
            key=lambda item: (-item["route_degree"], item["stop_id"])
        )

        route_rows = []
        for route_id in sorted(valid_routes):
            route = route_map[route_id]
            shared_stop_count = sum(
                1
                for stop_id in route_stops[route_id]
                if len(stop_routes[stop_id] & valid_routes) > 1
            )
            route_rows.append(
                {
                    "route_id": route_id,
                    "route_short_name": route.get("route_short_name", ""),
                    "route_long_name": route.get("route_long_name", ""),
                    "route_type": route.get("route_type", ""),
                    "unique_stops": len(route_stops[route_id]),
                    "shared_stop_count": shared_stop_count,
                    "scheduled_trips_on_date": trip_counts[route_id],
                    "intersecting_routes": len(adjacency[route_id]),
                }
            )

        input_path = Path(path)
        summary = {
            "input": input_path.name,
            "input_size_bytes": input_path.stat().st_size,
            "input_sha256": file_sha256(input_path),
            "gtfs_files": sorted(
                name for name in archive.namelist()
                if name.endswith(".txt") and "/" not in name
            ),
            "analysis_date": day.isoformat(),
            "agency_count": len(agencies),
            "route_count_in_feed": len(routes),
            "active_trip_count": len(trip_route),
            "routes_with_stop_times": len(valid_routes),
            "stop_count_in_feed": len(stops),
            "stops_used_by_active_trips": len(stop_rows),
            "route_graph_component_count": len(components),
            "largest_component_routes": len(components[0]) if components else 0,
            "isolated_routes": sum(
                1 for neighbours in adjacency.values() if not neighbours
            ),
            "limitations": [
                (
                    "Route links use exact shared GTFS stop_id values; "
                    "spatially adjacent stops with different IDs are not matched."
                ),
                (
                    "Trip counts are scheduled trips active on the selected date, "
                    "not observed operations or passenger volumes."
                ),
                (
                    "No road-network, travel-time, fare, capacity, reliability, "
                    "accessibility or demand data is evaluated."
                ),
                (
                    "A disconnected component is a data-structure finding, "
                    "not proof of a disconnected physical service."
                ),
            ],
        }

        return {
            "summary": summary,
            "routes": route_rows,
            "stops": stop_rows,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gtfs_zip")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--out", default="route-intelligence-output")
    args = parser.parse_args()

    analysis_date = date.fromisoformat(args.date)
    result = audit(args.gtfs_zip, analysis_date)
    output_dir = Path(args.out)
    output_dir.mkdir(parents=True, exist_ok=True)

    (output_dir / "summary.json").write_text(
        json.dumps(result["summary"], indent=2),
        encoding="utf-8",
    )

    for key in ("routes", "stops"):
        items = result[key]
        with (output_dir / f"{key}.csv").open(
            "w",
            newline="",
            encoding="utf-8",
        ) as output_file:
            if not items:
                continue
            writer = csv.DictWriter(
                output_file,
                fieldnames=list(items[0]),
            )
            writer.writeheader()
            writer.writerows(items)

    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
