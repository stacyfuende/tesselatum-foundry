# GEE reference spatial comparison

This report measures geometric agreement only. The original GEE export has no reliable acquisition-date metadata and is not independent flood truth.

- Original GEE features: 143
- GEE union area clipped to AOI: 2,023.02 ha
- Metric CRS: EPSG:32737

| Model | Model area (ha) | Intersection (ha) | GEE covered | IoU |
|---|---:|---:|---:|---:|
| Fixed threshold | 122,477.55 | 1,523.64 | 75.32% | 1.24% |
| TWI-adaptive | 128,049.81 | 1,538.99 | 76.07% | 1.20% |

## Interpretation limits

- The GEE export temporal window is unknown; this is not a like-for-like event comparison.
- Both datasets are model outputs, not observed flood truth.
- RTC gamma-nought and GEE GRD backscatter are different processing products.
- The Python TWI-like index from Copernicus DEM is not numerically equivalent to Hydrography90m CTI.
