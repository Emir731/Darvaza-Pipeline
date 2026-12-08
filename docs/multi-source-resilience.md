# Multi-source data resilience

`geography/source-registry.json` defines primary and independent corroborating sources for all 12 national geography modules.

## Operating rules

- Each source is grouped by the physical variable or product family it can validly corroborate.
- Optical, SAR, thermal, active-fire, reanalysis, vector hydrography and DEM products are not treated as interchangeable.
- Backups are retained as independent evidence. The registry explicitly prohibits silent source substitution.
- Before pixel-level comparison, products must be aligned for CRS, grid, vertical datum where relevant, acquisition time/season, QA mask and native resolution.
- Differences beyond a module-specific tolerance must be flagged for review; do not average conflicting sources automatically.
- Missing data remain missing. No synthetic elevations, water detections, temperatures or land-cover classes are generated to fill gaps.
- Preserve source IDs, product versions, timestamps, native resolution, CRS, QA, licence and processing version with every derived asset.

## Current implementation boundary

This change implements the complete 12-module source registry, machine validation and CI tests. It does **not** claim that every backup mission has already been ingested or fused. Automated cross-sensor raster ingestion, provider-health monitoring, and approved fusion products remain separate implementation stages. A catalogue entry is not evidence of a downloaded or validated raster.

## 3D elevation priority

The 3D terrain work should use native Copernicus GLO-30 pixels at substantially finer sampling than the current ~2.5 km national mesh, with NASADEM, ALOS AW3D30 and FABDEM retained as independent comparison surfaces. Compare DSM and terrain-adjusted DEM products carefully, align vertical datums, and keep per-pixel source/quality masks. Do not use Sentinel optical imagery as a substitute for elevation measurements.
