"""Deterministic candidate corridor assembly over an explicit stop-link graph."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any


class NetworkDesignError(ValueError):
    """Invalid network-design input."""


def _id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise NetworkDesignError(f"{label} must be a non-empty string up to 128 characters.")
    return value.strip()


def _path(
    graph: dict[str, list[tuple[str, float]]],
    origin: str,
    destination: str,
    blocked: set[str] | None = None,
):
    distances = {origin: 0.0}
    previous: dict[str, str] = {}
    queue = [(0.0, origin)]
    while queue:
        cost, current = heapq.heappop(queue)
        if cost > distances.get(current, math.inf):
            continue
        if current == destination:
            result = [destination]
            while result[-1] != origin:
                result.append(previous[result[-1]])
            return list(reversed(result)), cost
        for neighbour, weight in sorted(graph.get(current, [])):
            if blocked and neighbour in blocked and neighbour != destination:
                continue
            candidate = cost + weight
            known = distances.get(neighbour, math.inf)
            if candidate < known or (
                math.isclose(candidate, known) and current < previous.get(neighbour, "\uffff")
            ):
                distances[neighbour] = candidate
                previous[neighbour] = current
                heapq.heappush(queue, (candidate, neighbour))
    return None


def design_candidate_corridors(request: dict[str, Any]) -> dict[str, Any]:
    """Find minimum-cost stop sequences through supplied links and ordered waypoints.

    Links are treated as bidirectional unless one_way=true. Prohibited links are
    excluded in both directions. Costs are supplied edge lengths in metres.
    """
    if not isinstance(request, dict):
        raise NetworkDesignError("Request must be an object.")
    allowed = {"stops", "links", "terminal_pairs", "required_stop_ids", "prohibited_links"}
    if set(request) - allowed:
        raise NetworkDesignError("Request contains unsupported fields.")
    stops, links, pairs = request.get("stops"), request.get("links"), request.get("terminal_pairs")
    if not isinstance(stops, list) or not 2 <= len(stops) <= 200:
        raise NetworkDesignError("stops must contain 2–200 records.")
    if not isinstance(links, list) or not 1 <= len(links) <= 2000:
        raise NetworkDesignError("links must contain 1–2000 records.")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 50:
        raise NetworkDesignError("terminal_pairs must contain 1–50 records.")
    names: dict[str, str] = {}
    for index, stop in enumerate(stops):
        if not isinstance(stop, dict):
            raise NetworkDesignError(f"stops[{index}] must be an object.")
        sid = _id(stop.get("stop_id"), f"stops[{index}].stop_id")
        if sid in names:
            raise NetworkDesignError(f"Duplicate stop_id: {sid}.")
        if not isinstance(stop.get("name", sid), str):
            raise NetworkDesignError(f"stops[{index}].name must be a string.")
        names[sid] = stop.get("name", sid)
    required = request.get("required_stop_ids", [])
    if not isinstance(required, list):
        raise NetworkDesignError("required_stop_ids must be a list.")
    required = [_id(value, "required_stop_ids item") for value in required]
    if len(required) != len(set(required)) or set(required) - set(names):
        raise NetworkDesignError("Required stop IDs must be unique and exist in stops.")
    prohibited = set()
    for item in request.get("prohibited_links", []):
        if not isinstance(item, dict):
            raise NetworkDesignError("Each prohibited link must be an object.")
        a = _id(item.get("from_stop_id"), "prohibited from_stop_id")
        b = _id(item.get("to_stop_id"), "prohibited to_stop_id")
        prohibited.update(((a, b), (b, a)))
    graph: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for index, link in enumerate(links):
        if not isinstance(link, dict):
            raise NetworkDesignError(f"links[{index}] must be an object.")
        a = _id(link.get("from_stop_id"), "link from_stop_id")
        b = _id(link.get("to_stop_id"), "link to_stop_id")
        cost = link.get("cost_m")
        if a not in names or b not in names or a == b:
            raise NetworkDesignError(f"links[{index}] references invalid stop IDs.")
        if (
            isinstance(cost, bool)
            or not isinstance(cost, (int, float))
            or not math.isfinite(cost)
            or cost <= 0
        ):
            raise NetworkDesignError(f"links[{index}].cost_m must be finite and positive.")
        one_way = link.get("one_way", False)
        if not isinstance(one_way, bool):
            raise NetworkDesignError(f"links[{index}].one_way must be boolean.")
        if (a, b) not in prohibited:
            graph[a].append((b, float(cost)))
        if not one_way and (b, a) not in prohibited:
            graph[b].append((a, float(cost)))
    candidates = []
    for index, pair in enumerate(pairs):
        if not isinstance(pair, dict):
            raise NetworkDesignError(f"terminal_pairs[{index}] must be an object.")
        origin = _id(pair.get("origin_stop_id"), "origin_stop_id")
        destination = _id(pair.get("destination_stop_id"), "destination_stop_id")
        if origin not in names or destination not in names or origin == destination:
            raise NetworkDesignError(f"terminal_pairs[{index}] has invalid terminal IDs.")
        if origin in required or destination in required:
            raise NetworkDesignError("A terminal cannot also be a required stop.")
        waypoints = [origin, *required, destination]
        sequence, total = [], 0.0
        failed = None
        for start, end in zip(waypoints, waypoints[1:]):
            blocked_waypoints = set(required) - {end}
            if end != destination:
                blocked_waypoints.add(destination)
            segment = _path(graph, start, end, blocked_waypoints)
            if segment is None:
                failed = {"from_stop_id": start, "to_stop_id": end}
                break
            segment_ids, cost = segment
            sequence.extend(segment_ids if not sequence else segment_ids[1:])
            total += cost
        if failed:
            candidates.append({
                "candidate_id": f"corridor-{index + 1}",
                "status": "unroutable",
                "origin_stop_id": origin,
                "destination_stop_id": destination,
                "failed_segment": failed,
            })
        else:
            candidates.append({
                "candidate_id": f"corridor-{index + 1}",
                "status": "candidate",
                "origin_stop_id": origin,
                "destination_stop_id": destination,
                "stop_ids": sequence,
                "stop_names": [names[sid] for sid in sequence],
                "stop_count": len(sequence),
                "cost_m": round(total, 3),
                "required_stop_ids": required,
                "planner": "weighted-shortest-path-v1",
            })
    ranked = sorted(
        (item for item in candidates if item["status"] == "candidate"),
        key=lambda item: (item["cost_m"], item["candidate_id"]),
    )
    for rank, item in enumerate(ranked, 1):
        item["rank"] = rank
    return {
        "status": "completed" if ranked else "no_candidate",
        "planner_version": "1.0.0",
        "objective": "minimum supplied link cost",
        "cost_unit": "metres",
        "candidates": candidates,
        "limitations": [
            "Uses supplied network links and costs; it does not infer "
            "connections from coordinates.",
            "Returns candidate stop order only; pass each sequence to network.route "
            "for geometry and leg metrics.",
            "Does not evaluate demand, legal access, transfer quality, "
            "capacity, timetables, or coverage.",
            "Required stops are visited in the exact order supplied by the request.",
        ],
    }
