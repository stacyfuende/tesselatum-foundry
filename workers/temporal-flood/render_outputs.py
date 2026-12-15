"""Render reproducible figures from the temporal-flood screening outputs."""
from pathlib import Path
import json
import numpy as np
import geopandas as gpd
import rasterio
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path("outputs/research/2026-12-15")
GPKG = ROOT / "bura-sisal-flood-screening.gpkg"
CHANGE = ROOT / "change"
ROOT.mkdir(parents=True, exist_ok=True)

gdf = gpd.read_file(GPKG)
fixed = gdf[gdf["model"] == "fixed_threshold"]
adaptive = gdf[gdf["model"] == "twi_adaptive"]

fig, axes = plt.subplots(1, 2, figsize=(14, 7))
for ax, subset, title in [
    (axes[0], fixed, "Fixed VH threshold"),
    (axes[1], adaptive, "TWI-adaptive threshold"),
]:
    subset.plot(ax=ax, color="#D66A45", edgecolor="#6F3A2A", linewidth=0.18)
    ax.set_title(title)
    ax.set_xlabel("Longitude")
    ax.set_ylabel("Latitude")
    ax.grid(alpha=0.25, linewidth=0.4)
fig.suptitle(
    "Bura-Sisal flood-screening candidates | 15 Nov-15 Dec 2026\n"
    "Sentinel-1 RTC VH | ascending relative orbit 57 | 90 m analysis grid",
    fontsize=12,
)
fig.tight_layout()
fig.savefig(ROOT / "bura-sisal-model-output-map.png", dpi=200, bbox_inches="tight")
plt.close(fig)

stack_path = CHANGE / "bura_sisal_vh_by_acquisition.tif"
with rasterio.open(stack_path) as src:
    stack = src.read(masked=True)
fig, axes = plt.subplots(1, stack.shape[0], figsize=(5 * stack.shape[0], 5))
if stack.shape[0] == 1:
    axes = [axes]
dates = ["18 Nov 2026", "30 Nov 2026", "12 Dec 2026"]
for i, ax in enumerate(axes):
    ax.imshow(stack[i], cmap="gray", vmin=-25, vmax=-5)
    ax.set_title(dates[i] if i < len(dates) else f"Acquisition {i+1}")
    ax.set_xticks([])
    ax.set_yticks([])
fig.suptitle("Sentinel-1 VH backscatter by acquisition (dB) | relative orbit 57")
fig.tight_layout()
fig.savefig(ROOT / "bura-sisal-vh-acquisition-stack.png", dpi=200, bbox_inches="tight")
plt.close(fig)

delta_path = CHANGE / "bura_sisal_vh_first_to_last_delta.tif"
with rasterio.open(delta_path) as src:
    delta = src.read(1, masked=True)
fig, ax = plt.subplots(figsize=(8, 6))
im = ax.imshow(delta, cmap="RdBu", vmin=-6, vmax=6)
ax.set_title("VH backscatter change: 12 Dec minus 18 Nov 2026")
ax.set_xticks([])
ax.set_yticks([])
cb = fig.colorbar(im, ax=ax, shrink=0.8)
cb.set_label("Delta VH backscatter (dB)")
fig.tight_layout()
fig.savefig(ROOT / "bura-sisal-vh-first-to-last-change.png", dpi=200, bbox_inches="tight")
plt.close(fig)

stats = gdf.groupby("model").agg(
    polygons=("area_m2", "size"), area_m2=("area_m2", "sum")
).reindex(["fixed_threshold", "twi_adaptive"])
stats["area_ha"] = stats["area_m2"] / 10000
fig, ax = plt.subplots(figsize=(8, 5))
bars = ax.bar(
    np.arange(2), stats["area_ha"].values,
    tick_label=["Fixed threshold", "TWI-adaptive"],
)
ax.set_ylabel("Mapped candidate area (ha)")
ax.set_title("Candidate area by classification method")
ax.grid(axis="y", alpha=0.25)
for bar, (_, row) in zip(bars, stats.iterrows()):
    ax.text(
        bar.get_x() + bar.get_width() / 2, bar.get_height(),
        f'{row["area_ha"]:,.0f} ha\\n{int(row["polygons"])} polygons',
        ha="center", va="bottom",
    )
fig.tight_layout()
fig.savefig(ROOT / "bura-sisal-model-comparison.png", dpi=200, bbox_inches="tight")
plt.close(fig)

run_summary = json.loads((ROOT / "bura-sisal-flood-screening.run.json").read_text())
change_summary = json.loads((CHANGE / "bura_sisal_change_summary.json").read_text())
summary = {
    "study_area": "Bura-Sisal, Taita Taveta County, Kenya",
    "period": "2026-11-15 to 2026-12-15 (end-exclusive)",
    "sensor": "Sentinel-1 RTC VH",
    "orbit": "ascending, relative orbit 57",
    "acquisitions_utc": [s["acquired_utc"] for s in change_summary["scenes"]],
    "analysis_grid": "90 m; EPSG:32737",
    "terrain": "Copernicus DEM GLO-30; D8-derived TWI-like index",
    "fixed_threshold": {
        "polygons": run_summary["statistics"]["fixed_polygon_count"],
        "area_ha": run_summary["statistics"]["fixed_area_m2"] / 10000,
    },
    "twi_adaptive": {
        "polygons": run_summary["statistics"]["adaptive_polygon_count"],
        "area_ha": run_summary["statistics"]["adaptive_area_m2"] / 10000,
    },
    "adaptive_minus_fixed_ha": run_summary["statistics"]["area_difference_m2"] / 10000,
    "change_diagnostic": {
        "matched_relative_orbit": change_summary["matched_relative_orbit"],
        "paired_valid_pixels": change_summary["paired_valid_pixel_count"],
        "median_delta_db": change_summary["delta_median_db"],
        "p10_delta_db": change_summary["delta_p10_db"],
        "p90_delta_db": change_summary["delta_p90_db"],
    },
    "limitations": [
        "Exploratory screening only; not a validated flood extent.",
        "No independent flood reference data used.",
        "Forest and permanent-water masks are not yet integrated in the Python pipeline.",
        "DEM-derived TWI is not numerically equivalent to GEE Hydrography90m CTI.",
        "Original GEE export temporal metadata is unavailable; direct temporal validation is pending.",
    ],
}
(ROOT / "research-summary.json").write_text(json.dumps(summary, indent=2))
print("Rendered maps, charts, and research-summary.json in", ROOT)
