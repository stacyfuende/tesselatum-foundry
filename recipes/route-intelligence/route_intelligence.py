#!/usr/bin/env python3
"""Build a reproducible GTFS route-network structure audit (stdlib only).

This measures scheduled GTFS structure, not real-world service quality, road
connectivity, accessibility, or passenger outcomes. Input is a local GTFS ZIP.
"""
from __future__ import annotations
import argparse, csv, json, zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

def rows(zf, name):
    try:
        with zf.open(name) as f:
            return list(csv.DictReader((line.decode("utf-8-sig") for line in f)))
    except KeyError:
        return []

def active_services(zf, day):
    key = day.strftime("%Y%m%d")
    active = set()
    for r in rows(zf, "calendar.txt"):
        start, end = r.get("start_date", ""), r.get("end_date", "")
        if start and end and start <= key <= end and r.get(day.strftime("%A").lower()) == "1":
            active.add(r["service_id"])
    for r in rows(zf, "calendar_dates.txt"):
        if r.get("date") == key:
            if r.get("exception_type") == "1": active.add(r["service_id"])
            elif r.get("exception_type") == "2": active.discard(r["service_id"])
    return active

def audit(path, day):
    with zipfile.ZipFile(path) as zf:
        agencies = rows(zf, "agency.txt")
        routes = rows(zf, "routes.txt")
        trips = rows(zf, "trips.txt")
        stop_times = rows(zf, "stop_times.txt")
        stops = rows(zf, "stops.txt")
        if not routes or not trips or not stop_times:
            raise ValueError("GTFS must include routes.txt, trips.txt and stop_times.txt")
        active = active_services(zf, day) if rows(zf, "calendar.txt") or rows(zf, "calendar_dates.txt") else None
        trip_route, trip_service = {}, {}
        for t in trips:
            if active is None or t.get("service_id") in active:
                trip_route[t["trip_id"]] = t["route_id"]
                trip_service[t["trip_id"]] = t.get("service_id", "")
        route_stops = defaultdict(set)
        stop_routes = defaultdict(set)
        trip_counts = Counter()
        trip_stop_order = defaultdict(list)
        for t in trips:
            if t["trip_id"] in trip_route: trip_counts[trip_route[t["trip_id"]]] += 1
        for st in stop_times:
            tid = st.get("trip_id")
            if tid not in trip_route: continue
            rid, sid = trip_route[tid], st.get("stop_id")
            if not sid: continue
            route_stops[rid].add(sid); stop_routes[sid].add(rid)
            try: seq = int(st.get("stop_sequence", "0"))
            except ValueError: seq = 0
            trip_stop_order[tid].append((seq, sid))
        route_map = {r["route_id"]: r for r in routes}
        valid_routes = set(route_map) & set(route_stops)
        # Route graph: two routes are adjacent when they share a GTFS stop_id.
        adjacency = {rid: set() for rid in valid_routes}
        for rid in valid_routes:
            for sid in route_stops[rid]:
                adjacency[rid].update(stop_routes[sid] & valid_routes)
            adjacency[rid].discard(rid)
        components, unseen = [], set(valid_routes)
        while unseen:
            seed = unseen.pop(); stack = [seed]; comp = {seed}
            while stack:
                cur = stack.pop()
                for nxt in adjacency[cur] & unseen:
                    unseen.remove(nxt); comp.add(nxt); stack.append(nxt)
            components.append(comp)
        components.sort(key=len, reverse=True)
        stop_rows = []
        stop_names = {s["stop_id"]: s.get("stop_name", "") for s in stops}
        for sid, rids in stop_routes.items():
            if rids:
                stop_rows.append({"stop_id": sid, "stop_name": stop_names.get(sid, ""),
                                  "route_degree": len(rids), "routes": "|".join(sorted(rids))})
        stop_rows.sort(key=lambda x: (-x["route_degree"], x["stop_id"]))
        route_rows = []
        for rid in sorted(valid_routes):
            r = route_map[rid]
            route_rows.append({"route_id": rid, "route_short_name": r.get("route_short_name", ""),
                "route_long_name": r.get("route_long_name", ""), "route_type": r.get("route_type", ""),
                "unique_stops": len(route_stops[rid]), "shared_stop_count": sum(1 for s in route_stops[rid] if len(stop_routes[s]) > 1),
                "scheduled_trips_on_date": trip_counts[rid], "intersecting_routes": len(adjacency[rid])})
        summary = {
            "input": Path(path).name, "analysis_date": day.isoformat(),
            "agency_count": len(agencies), "route_count_in_feed": len(routes),
            "active_trip_count": len(trip_route), "routes_with_stop_times": len(valid_routes),
            "stop_count_in_feed": len(stops), "stops_used_by_active_trips": len(stop_routes),
            "route_graph_component_count": len(components),
            "largest_component_routes": len(components[0]) if components else 0,
            "isolated_routes": sum(1 for v in adjacency.values() if not v),
            "limitations": [
                "Route links use exact shared GTFS stop_id values; spatially adjacent stops with different IDs are not matched.",
                "Trip counts are scheduled trips active on the selected date, not observed operations or passenger volumes.",
                "No road-network, travel-time, fare, capacity, reliability, accessibility or demand data is evaluated.",
                "A disconnected component is a data-structure finding, not proof of a disconnected physical service."
            ]
        }
        return {"summary": summary, "routes": route_rows, "stops": stop_rows}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("gtfs_zip"); p.add_argument("--date", default=date.today().isoformat())
    p.add_argument("--out", default="route-intelligence-output")
    a = p.parse_args(); day = date.fromisoformat(a.date)
    result = audit(a.gtfs_zip, day); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(result["summary"], indent=2), encoding="utf-8")
    for key in ("routes", "stops"):
        items = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(items[0]) if items else [])
            if items: w.writeheader(); w.writerows(items)
    print(json.dumps(result["summary"], indent=2))
if __name__ == "__main__": main()
