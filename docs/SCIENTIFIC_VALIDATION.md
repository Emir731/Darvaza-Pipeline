# Darvaza Watch — Scientific validation protocol

**Project status:** research prototype with reproducible satellite processing  
**Study area:** user-supplied Darvaza Gas Crater polygon, Turkmenistan  
**Operational CRS:** WGS 84 / UTM zone 40N (EPSG:32640)  
**Status reviewed:** 17 November 2026

## Executive summary

Darvaza Watch combines public satellite observations with reproducible processing and a public dashboard. It documents what available observations show, including when a source has no usable observation. It does not claim that a satellite pixel is a direct thermometer for the crater flame or that a map difference proves physical change.

The supplied polygon is the current project AOI. It is not a cadastral, geological or field-surveyed boundary. It is displayed over reference imagery for visual inspection only.

## Data and products

| Source | Product used | Native / meaningful scale | What it can support |
|---|---|---:|---|
| Landsat 8/9 Collection 2 Level-2 | MNDWI, ST_B10 | MNDWI 30 m; thermal detail about 100 m | Surface reflectance patterns and land-surface temperature context |
| Sentinel-2 L2A | MNDWI from B03/B11 | 20 m (B11) | Surface / moisture / water-index context |
| Sentinel-1 RTC | VV backscatter | Source product grid, commonly 10 m posting | Radar backscatter context; sensitive to surface, geometry and moisture |
| NASA FIRMS VIIRS | Active-fire / thermal-anomaly detections | 375 m | Regional hotspot evidence, not crater temperature |
| NASA FIRMS MODIS | Active-fire / thermal-anomaly detections | about 1 km | Regional hotspot evidence, not crater temperature |

Nominal pixel size is not the same as the ability to resolve a small target. A crater much smaller than a VIIRS or MODIS pixel can be missed or mixed with its surroundings.

## Processing controls

- Satellite scenes are filtered against the project polygon footprint where catalogue geometry is available.
- Raster windows are reprojected to EPSG:32640 and masked to AOI pixel centres.
- Landsat Collection 2 surface reflectance uses the documented scale/offset. ST_B10 uses the USGS scale equation: K = DN × 0.00341802 + 149.0.
- Landsat QA_PIXEL / QA_RADSAT and Sentinel-2 SCL masks are applied.
- Landsat ST_QA is used only when it is actually available in the catalogue. The optional project screen of <=3 K is a project QC choice, not a USGS pass/fail rule. If ST_QA is absent, the product is flagged as uncertainty-not-screened.
- Sentinel-1 VV linear power is converted to dB only for positive, finite input values.
- Products below the minimum usable AOI coverage are skipped with diagnostics. Missing values are never replaced with guessed values.
- Change products require the same sensor, product, comparison tile/path/orbit and exactly matching raster grid. A project-selected minimum of 20 common valid pixels prevents tiny samples from being presented as maps. This is a minimum-support safeguard, not a scientific accuracy threshold. Difference statistics remain exploratory.

## Temperature validation plan

### Current status

**Not independently validated.** No in-situ, time-matched crater-surface temperature logger or scale-matched independent thermal reference has been supplied. Landsat ST_B10 is a land-surface-temperature retrieval, not flame, gas, subsurface or crater-core temperature.

The small AOI is substantially smaller than the meaningful thermal detail of Landsat ST_B10. Resampling a thermal raster onto a finer grid does not create finer thermal information. MODIS and VIIRS detections are even coarser and are hotspot flags, not a calibration reference.

### Required evidence before claiming validation

1. Obtain safe, authorized, time-stamped ground measurements from a qualified field team, with sensor calibration certificates, location uncertainty, surface emissivity / measurement protocol and documented weather conditions.
2. Match measurements to satellite overpass times and compare only spatially representative footprints.
3. Report sample count, bias, MAE, RMSE, uncertainty intervals and missing-data fraction.
4. Keep a holdout set that is not used to tune the retrieval or thresholds.
5. Publish the raw reference data or a reproducible, privacy-safe summary and its provenance.

Until then, show the product as **satellite land-surface temperature — not independently validated**.

## Boundary validation plan

### Current status

**Visual review only.** The project polygon came from the project owner. No survey-grade control points or authoritative measured crater outline have been supplied.

### Required evidence

- Compare the polygon with a clearly dated, high-resolution orthorectified reference image.
- Record image provider, acquisition date, ground sample distance, coordinate reference system and geolocation uncertainty.
- Have an independent reviewer digitize the visible rim using a documented rule (inner rim, outer rim or thermal footprint must not be mixed).
- Where field access is permitted and safe, collect survey-grade GNSS control points through a qualified team.
- Report polygon area, perimeter, positional uncertainty and intersection-over-union / boundary-distance metrics against the reference outline.

Do not relabel the current polygon as surveyed until those records exist.

## Change-detection validation plan

### Current status

**Exploratory only.** The pipeline withholds comparisons with fewer than 20 common valid pixels inside the AOI. This project-selected floor reduces unstable tiny-sample summaries but does not establish statistical significance or spatial representativeness. A same-grid difference is not automatically a real environmental change. Residual registration shifts, atmospheric effects, viewing geometry, cloud/shadow contamination, speckle and seasonal differences can all create apparent change.

### Required checks

1. Co-register each image pair against stable, non-changing reference features and report residual RMSE in metres and pixels.
2. Use consistent season, acquisition geometry, sensor, processing level and masks.
3. Estimate a noise floor from stable reference targets outside the crater AOI.
4. Test the change method on synthetic unchanged pairs and known-change / known-no-change examples.
5. Compare results with an independent source or manually reviewed high-resolution reference.
6. Report effect size, uncertainty, valid-pixel fraction and sensitivity to thresholds.
7. Do not publish a physical-change claim when the signal is within the estimated registration / noise envelope.

## FIRMS interpretation

Each feed check is stored separately from detections. A checked zero means the feed returned no points inside the project polygon for that request window. It does not mean that the crater is inactive. A feed that failed or was not configured must remain unknown, not zero.

For scientific time series, prefer standard science-quality archive products when they become available; near-real-time detections are operational data and may be replaced as standard processing completes. Preserve feed name, platform, acquisition time, confidence / quality fields and retrieval timestamp.

## Reproducibility and quality gates

A competition submission should include:

- Source repository and exact commit SHA.
- Pipeline run URL and generated manifest timestamp.
- Source catalogue IDs and acquisition times.
- Processing version, parameters, CRS and masks.
- Unit tests for AOI masking, scale factors, nodata, quality masks, feed history and change calculations.
- A complete warning / error log.
- A clear distinction between **processed**, **quality-screened**, **visually reviewed** and **independently validated**.

## References

- USGS, [Landsat Collection 2 Surface Temperature](https://www.usgs.gov/landsat-missions/landsat-collection-2-surface-temperature) — scale factor, inputs and known limitations.
- USGS, [Landsat Collection 2 Quality Assessment Bands](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands) — ST_QA and QA band meaning.
- NASA FIRMS, [Active Fire Data](https://firms.modaps.eosdis.nasa.gov/content/active_fire/) — VIIRS / MODIS products and science-quality archive guidance.
- NASA FIRMS, [Fire Alert Notes](https://firms.modaps.eosdis.nasa.gov/alerts/notes.php) — confidence caveats and reasons detections may be missed.
- Copernicus Data Space, [Sentinel-1 documentation](https://documentation.dataspace.copernicus.eu/Data/Sentinel1.html) — RTC / backscatter product context.
- Copernicus, [Sentinel-2 Level-2A product characteristics](https://sentinels.copernicus.eu/sentinel-data-access/sentinel-products/sentinel-2-data-products/collection-1-level-2a) — SCL and product characteristics.

## Competition-safe claim

> Darvaza Watch is a reproducible satellite-observation platform that combines Landsat, Sentinel-1, Sentinel-2 and NASA FIRMS records, applies explicit quality screening, preserves no-detection and missing-data states, and visualizes observations with transparent uncertainty notes. Its current outputs are monitoring evidence and exploratory comparisons; field validation and independent change verification remain future work.
