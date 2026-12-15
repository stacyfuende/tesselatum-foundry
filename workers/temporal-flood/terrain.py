"""DEM-derived terrain wetness proxy using a D8 flow-accumulation workflow."""
from __future__ import annotations

import heapq
import math

import numpy as np
from scipy import ndimage


def priority_flood_fill(dem: np.ndarray, valid: np.ndarray | None = None) -> np.ndarray:
    """Fill interior depressions using a priority-flood surface.

    This is a hydrological conditioning step. It does not breach barriers.
    """
    z = np.asarray(dem, dtype=np.float64)
    mask = np.isfinite(z) if valid is None else (np.asarray(valid, bool) & np.isfinite(z))
    if z.ndim != 2 or not mask.any():
        raise ValueError("DEM must be a non-empty 2-D raster with valid cells")
    h, w = z.shape
    filled = z.copy()
    visited = np.zeros((h, w), dtype=bool)
    heap: list[tuple[float, int, int]] = []
    for r in range(h):
        for c in (0, w - 1):
            if mask[r, c] and not visited[r, c]:
                visited[r, c] = True
                heapq.heappush(heap, (filled[r, c], r, c))
    for c in range(w):
        for r in (0, h - 1):
            if mask[r, c] and not visited[r, c]:
                visited[r, c] = True
                heapq.heappush(heap, (filled[r, c], r, c))
    neighbours = [(-1, -1), (-1, 0), (-1, 1), (0, -1),
                  (0, 1), (1, -1), (1, 0), (1, 1)]
    while heap:
        elev, r, c = heapq.heappop(heap)
        for dr, dc in neighbours:
            rr, cc = r + dr, c + dc
            if not (0 <= rr < h and 0 <= cc < w) or visited[rr, cc] or not mask[rr, cc]:
                continue
            visited[rr, cc] = True
            filled[rr, cc] = max(filled[rr, cc], elev)
            heapq.heappush(heap, (filled[rr, cc], rr, cc))
    filled[~mask] = np.nan
    return filled


def d8_flow_accumulation(dem_filled: np.ndarray, cell_size_m: float,
                         valid: np.ndarray | None = None) -> np.ndarray:
    """Compute contributing-cell counts by routing each cell to steepest downslope neighbour."""
    z = np.asarray(dem_filled, dtype=np.float64)
    mask = np.isfinite(z) if valid is None else (np.asarray(valid, bool) & np.isfinite(z))
    if z.ndim != 2 or cell_size_m <= 0:
        raise ValueError("Expected a 2-D DEM and positive cell size")
    h, w = z.shape
    offsets = [(-1, -1), (-1, 0), (-1, 1), (0, -1),
               (0, 1), (1, -1), (1, 0), (1, 1)]
    distances = [cell_size_m * math.sqrt(2) if dr and dc else cell_size_m for dr, dc in offsets]
    receiver = np.full((h, w), -1, dtype=np.int64)
    indegree = np.zeros((h, w), dtype=np.uint8)
    for r in range(h):
        for c in range(w):
            if not mask[r, c]:
                continue
            best_slope = 0.0
            best = -1
            for (dr, dc), dist in zip(offsets, distances):
                rr, cc = r + dr, c + dc
                if 0 <= rr < h and 0 <= cc < w and mask[rr, cc]:
                    slope = (z[r, c] - z[rr, cc]) / dist
                    if slope > best_slope:
                        best_slope, best = slope, rr * w + cc
            receiver[r, c] = best
            if best >= 0:
                indegree.flat[best] += 1
    accum = np.zeros((h, w), dtype=np.float64)
    accum[mask] = 1.0
    queue = [int(i) for i in np.flatnonzero(mask & (indegree == 0))]
    head = 0
    while head < len(queue):
        idx = queue[head]
        head += 1
        target = receiver.flat[idx]
        if target >= 0:
            accum.flat[target] += accum.flat[idx]
            indegree.flat[target] -= 1
            if indegree.flat[target] == 0:
                queue.append(int(target))
    accum[~mask] = np.nan
    return accum


def terrain_wetness_index(dem: np.ndarray, cell_size_m: float,
                          valid: np.ndarray | None = None) -> np.ndarray:
    """Calculate ln(specific catchment area / tan(slope)) from a DEM.

    This is a DEM-derived TWI-like index. Values are not interchangeable with
    Hydrography90m CTI without calibration; the threshold must be re-estimated.
    """
    z = np.asarray(dem, dtype=np.float64)
    mask = np.isfinite(z) if valid is None else (np.asarray(valid, bool) & np.isfinite(z))
    filled = priority_flood_fill(z, mask)
    accum = d8_flow_accumulation(filled, cell_size_m, mask)
    gy, gx = np.gradient(filled, cell_size_m)
    slope = np.arctan(np.hypot(gx, gy))
    specific_area = np.maximum(accum * cell_size_m / 8.0, cell_size_m / 8.0)
    tan_slope = np.maximum(np.tan(slope), 1e-4)
    twi = np.log(specific_area / tan_slope)
    twi[~mask] = np.nan
    return twi.astype(np.float32)
