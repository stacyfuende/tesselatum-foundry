"""Spatial comparison of original GEE polygons and current RTC model outputs.

Metrics describe geometric agreement only. The GEE export has no verified
acquisition window and is not independent flood truth. This script is run by CI.
"""
from pathlib import Path
import json
import geopandas as gpd
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path("outputs/research/2026-12-15")
GEE = Path("workers/temporal-flood/reference/gee/gee-twi-adaptive-flood-candidates.geojson")
AOI = Path("workers/temporal-flood/aoi/bura-sisal-study-area.geojson")
GPKG = ROOT / "bura-sisal-flood-screening.gpkg"
OUT = ROOT / "gee-spatial-comparison"
OUT.mkdir(parents=True, exist_ok=True)

aoi = gpd.read_file(AOI)
gee = gpd.read_file(GEE)
models = gpd.read_file(GPKG)
if aoi.crs is None or gee.crs is None or models.crs is None:
    raise ValueError("AOI, GEE reference, and model outputs must all declare a CRS.")
if "model" not in models or "area_m2" not in models:
    raise ValueError("Model GeoPackage must contain model and area_m2 fields.")

# Use one metric CRS for all area calculations and clip all sources to the AOI.
metric_crs = aoi.estimate_utm_crs()
aoi_u = aoi.to_crs(metric_crs)
aoi_geom = aoi_u.geometry.union_all()
gee_u = gee.to_crs(metric_crs)
model_u = models.to_crs(metric_crs)
gee_geom = gee_u.geometry.union_all().intersection(aoi_geom)
if gee_geom.is_empty:
    raise ValueError("GEE reference export does not intersect the study AOI.")

gee_area = gee_geom.area
results = {}
overlay_layers = [gpd.GeoDataFrame({"layer": ["GEE reference"]}, geometry=[gee_geom], crs=metric_crs)]

for model_name in ("fixed_threshold", "twi_adaptive"):
    subset = model_u[model_u["model"] == model_name]
    model_geom = subset.geometry.union_all().intersection(aoi_geom)
    intersection = gee_geom.intersection(model_geom)
    union = gee_geom.union(model_geom)
    model_area = model_geom.area
    inter_area = intersection.area
    union_area = union.area
    results[model_name] = {
        "polygon_count": int(len(subset)),
        "candidate_area_ha": model_area / 10000,
        "intersection_with_gee_ha": inter_area / 10000,
        "gee_reference_area_ha": gee_area / 10000,
        "model_area_intersecting_gee_pct": (inter_area / model_area * 100) if model_area else None,
        "gee_area_covered_by_model_pct": (inter_area / gee_area * 100) if gee_area else None,
        "intersection_over_union_pct": (inter_area / union_area * 100) if union_area else None,
        "symmetric_difference_ha": (model_geom.symmetric_difference(gee_geom).area / 10000),
    }
    overlay_layers.append(gpd.GeoDataFrame(
        {"layer": [model_name]}, geometry=[model_geom], crs=metric_crs
    ))
    if not intersection.is_empty:
        overlay_layers.append(gpd.GeoDataFrame(
            {"layer": [f"{model_name}_intersection"]},
            geometry=[intersection], crs=metric_crs
        ))

# Save the exact geometries used for the comparison.
overlay = gpd.GeoDataFrame(
    pd.concat(overlay_layers, ignore_index=True), crs=metric_crs
)
overlay.to_file(OUT / "gee-model-spatial-overlays.gpkg", layer="overlays", driver="GPKG")

summary = {
    "study_area": "Bura-Sisal, Taita Taveta County, Kenya",
    "gee_reference_features": int(len(gee)),
    "gee_reference_original_area_ha_attribute_sum": float(gee["area_m2"].sum() / 10000)
        if "area_m2" in gee.columns else None,
    "comparison_crs": str(metric_crs),
    "comparison_basis": "Geometric overlap after clipping both datasets to the AOI.",
    "gee_temporal_metadata": "Not available in source export; temporal equivalence is unconfirmed.",
    "interpretation": "Spatial agreement only. The GEE polygons are a model-derived reference, not independent flood truth.",
    "models": results,
}
(OUT / "gee-spatial-comparison.json").write_text(json.dumps(summary, indent=2))

# Figure: GEE reference, adaptive result, and their intersection.
gee_gdf = gpd.GeoDataFrame(geometry=[gee_geom], crs=metric_crs)
adaptive = model_u[model_u["model"] == "twi_adaptive"]
adaptive_geom = adaptive.geometry.union_all().intersection(aoi_geom)
intersection = gee_geom.intersection(adaptive_geom)
fig, axes = plt.subplots(1, 3, figsize=(16, 6))
for ax, geom, title, color in [
    (axes[0], gee_geom, "Original GEE reference", "#777777"),
    (axes[1], adaptive_geom, "RTC + DEM TWI-adaptive", "#D66A45"),
    (axes[2], intersection, "Shared spatial area", "#3C8DAD"),
]:
    gpd.GeoSeries([aoi_geom], crs=metric_crs).boundary.plot(ax=ax, color="#333333", linewidth=0.5)
    gpd.GeoSeries([geom], crs=metric_crs).plot(ax=ax, color=color, edgecolor="none")
    ax.set_title(title)
    ax.set_aspect("equal")
    ax.set_axis_off()
fig.suptitle("Bura-Sisal | geometric comparison (not accuracy validation)", fontsize=13)
fig.tight_layout()
fig.savefig(OUT / "gee-model-spatial-comparison.png", dpi=200, bbox_inches="tight")
plt.close(fig)

# Compact metric chart for research slides.
labels = ["Fixed threshold", "TWI-adaptive"]
iou = [results["fixed_threshold"]["intersection_over_union_pct"],
       results["twi_adaptive"]["intersection_over_union_pct"]]
covered = [results["fixed_threshold"]["gee_area_covered_by_model_pct"],
           results["twi_adaptive"]["gee_area_covered_by_model_pct"]]
fig, ax = plt.subplots(figsize=(8, 5))
x = range(2)
w = 0.36
b1 = ax.bar([i - w/2 for i in x], iou, w, label="Intersection over union")
b2 = ax.bar([i + w/2 for i in x], covered, w, label="GEE area covered")
ax.set_xticks(list(x), labels)
ax.set_ylabel("Geometric overlap (%)")
ax.set_ylim(0, 100)
ax.set_title("Spatial agreement with original GEE export")
ax.legend()
ax.grid(axis="y", alpha=0.25)
for bars in (b1, b2):
    for bar in bars:
        ax.text(bar.get_x()+bar.get_width()/2, bar.get_height(),
                f"{bar.get_height():.1f}%", ha="center", va="bottom")
fig.tight_layout()
fig.savefig(OUT / "gee-model-overlap-metrics.png", dpi=200, bbox_inches="tight")
plt.close(fig)

report = [
    "# GEE reference spatial comparison",
    "",
    "This report measures geometric agreement only. The original GEE export has no reliable acquisition-date metadata and is not independent flood truth.",
    "",
    f"- Original GEE features: {len(gee)}",
    f"- GEE union area clipped to AOI: {gee_area/10000:,.2f} ha",
    f"- Metric CRS: {metric_crs}",
    "",
    "| Model | Model area (ha) | Intersection (ha) | GEE covered | IoU |",
    "|---|---:|---:|---:|---:|",
]
for key, label in [("fixed_threshold", "Fixed threshold"), ("twi_adaptive", "TWI-adaptive")]:
    r = results[key]
    report.append(
        f"| {label} | {r['candidate_area_ha']:,.2f} | {r['intersection_with_gee_ha']:,.2f} | "
        f"{r['gee_area_covered_by_model_pct']:.2f}% | {r['intersection_over_union_pct']:.2f}% |"
    )
report += [
    "",
    "## Interpretation limits",
    "",
    "- The GEE export temporal window is unknown; this is not a like-for-like event comparison.",
    "- Both datasets are model outputs, not observed flood truth.",
    "- RTC gamma-nought and GEE GRD backscatter are different processing products.",
    "- The Python TWI-like index from Copernicus DEM is not numerically equivalent to Hydrography90m CTI.",
]
(OUT / "README.md").write_text("\n".join(report) + "\n")
print(json.dumps(summary, indent=2))
