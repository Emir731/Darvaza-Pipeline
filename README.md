# Darvaza Watch — processing pipeline

Automated discovery and first-pass raster processing for the Darvaza gas crater study area in Turkmenistan. The workflow publishes a manifest and raster products to `Emir731/Darvaza-Data`.

## Data sources

| Source | Catalogue / provider | Implemented use |
|---|---|---|
| Landsat 8/9 Collection 2 Level-2 | Microsoft Planetary Computer | Surface-reflectance MNDWI and ST_B10 land-surface temperature (Kelvin, about 100 m thermal detail); QA_PIXEL masking and ST_QA uncertainty screening when the catalogue exposes that optional band; otherwise uncertainty is explicitly marked unavailable |
| Sentinel-1 RTC | Microsoft Planetary Computer | VV backscatter converted from linear power to dB |
| Sentinel-2 L2A | Microsoft Planetary Computer | MNDWI on the native 20 m SWIR1 grid; SCL cloud/shadow/snow masking |
| VIIRS | NASA FIRMS | Active-fire point detections as CSV metadata, when returned |
| MODIS | NASA FIRMS | Active-fire point detections as CSV metadata, when returned |

NISAR is not used. The `MUSA-ANN1/DancingWithTheSARs` repository is reference material only and is not modified or copied.

## Automated workflow

The daily workflow (`05:17 UTC`) and manual dispatch:

1. Searches STAC catalogues for scenes intersecting the configured AOI.
2. Signs Planetary Computer asset links and records scene provenance.
3. Queries the four FIRMS feeds (three VIIRS platforms and MODIS); records checked-zero, unavailable and unconfigured states distinctly, plus daily counts.
4. Downloads only the AOI raster windows for up to 12 most recent unique scenes.
5. Reprojects bands to local UTM grids, applies sensor-specific quality masks and calculates Landsat/Sentinel-2 MNDWI, Landsat ST_B10 surface temperature (Kelvin at 100 m native thermal resolution), or Sentinel-1 VV backscatter.
6. Writes GeoTIFF rasters and PNG previews; records valid-pixel coverage and processing metadata.
7. Creates exploratory differences only for the same sensor/product and same Landsat path/row, Sentinel-2 tile or Sentinel-1 relative orbit/pass; grid equality alone is not treated as validation.
8. Validates the manifest, runs unit tests, uploads a workflow artifact and publishes manifest plus assets to the data repository feature branch.

## Current scientific limitations

- The AOI is the user-drawn GeoJSON polygon, not a surveyed boundary. The website can display it over satellite imagery for visual review, but this is not a field-survey comparison.
- Processing is first-pass. Landsat ST_QA uncertainty is screened at <=3 K when supplied (a project-selected QC cutoff, not a USGS rule). Some catalogue scenes do not expose ST_QA; those temperature products are retained with an explicit uncertainty-unavailable flag and still need independent validation.
- Difference rasters are exploratory pixel-value differences, **not validated environmental-change measurements**. Sub-pixel co-registration, stable-target noise analysis and independent reference checks remain outstanding.
- Sentinel-1 VV backscatter is not a thermal measurement.
- FIRMS VIIRS/MODIS detections are coarse-resolution hotspot detections, not calibrated crater-temperature measurements. A checked zero is saved in `fire-detection-history.json`; it does not prove that no heat source exists. Daily history accumulates only while scheduled publishing succeeds.
- Landsat ST_B10 provides an atmospheric-corrected land-surface-temperature product in Kelvin. Thermal detail is approximately 100 m; a 30 m display grid must not be interpreted as 30 m thermal resolution. It is not a direct measurement of flame, subsurface gas, or crater-core temperature.
- Raster assets are AOI subsets, not complete satellite scenes.

## Validation status and limits\n\nThe pipeline publishes an explicit `scientific_validation` status. Temperature is marked `not_independently_validated` because there is no in-situ crater-surface logger or scale-matched reference. The boundary is marked `visual_review_only` because no survey control points were supplied. Change products remain `exploratory_only` until co-registration and independent reference validation are completed.\n\nSee [Scientific validation protocol](docs/SCIENTIFIC_VALIDATION.md) for the evidence required to validate temperature, the study boundary and change products. The [competition brief](docs/COMPETITION_BRIEF.md) includes the project pitch and a short live-demo script.

## Repository configuration

In **Settings → Secrets and variables → Actions**:

- Variable `DATA_REPOSITORY`: `Emir731/Darvaza-Data`
- Secret `DATA_REPO_TOKEN`: fine-grained token with Contents read/write permission on the data repository
- Secret `FIRMS_MAP_KEY`: NASA FIRMS MAP_KEY

The workflow publishes to `feature/darvaza-3d-observatory`; it does not write to either repository's `main` branch.

## Local checks

```bash
python -m pip install -r requirements.txt
python scripts/discover_scenes.py
python scripts/validate_manifest.py build/manifest.json
python scripts/process_rasters.py
python scripts/validate_manifest.py build/manifest.json
python -m unittest discover -s tests -v
```

## Outputs

- `build/manifest.json`: observations, source health, processing provenance and product references
- `build/assets/products/<source>/`: AOI GeoTIFFs and PNG previews
- `build/assets/products/change/`: experimental same-sensor pixel-difference products
- `build/products/index.json`: processing inventory and per-scene failures
