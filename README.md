# Darvaza Watch — processing pipeline

Automated discovery and first-pass raster processing for the Darvaza gas crater study area in Turkmenistan. The workflow publishes a manifest and raster products to `Emir731/Darvaza-Data`.

## Data sources

| Source | Catalogue / provider | Implemented use |
|---|---|---|
| Landsat 8/9 Collection 2 Level-2 | Microsoft Planetary Computer | Surface-reflectance MNDWI and ST_B10 land-surface temperature (Kelvin, 100 m native thermal grid); QA_PIXEL masking |
| Sentinel-1 RTC | Microsoft Planetary Computer | VV backscatter converted from linear power to dB |
| Sentinel-2 L2A | Microsoft Planetary Computer | MNDWI; SCL cloud/shadow/snow masking |
| VIIRS | NASA FIRMS | Active-fire point detections as CSV metadata, when returned |
| MODIS | NASA FIRMS | Active-fire point detections as CSV metadata, when returned |

NISAR is not used. The `MUSA-ANN1/DancingWithTheSARs` repository is reference material only and is not modified or copied.

## Automated workflow

The daily workflow (`05:17 UTC`) and manual dispatch:

1. Searches STAC catalogues for scenes intersecting the configured AOI.
2. Signs Planetary Computer asset links and records scene provenance.
3. Queries the four FIRMS feeds (three VIIRS platforms and MODIS); records empty, unavailable and successful feeds distinctly.
4. Downloads only the AOI raster windows for up to 12 most recent unique scenes.
5. Reprojects bands to local UTM grids, applies sensor-specific quality masks and calculates Landsat/Sentinel-2 MNDWI, Landsat ST_B10 surface temperature (Kelvin at 100 m native thermal resolution), or Sentinel-1 VV backscatter.
6. Writes GeoTIFF rasters and PNG previews; records valid-pixel coverage and processing metadata.
7. Creates last-two-scene pixel-difference products only when sensor, product and raster grid match.
8. Validates the manifest, runs unit tests, uploads a workflow artifact and publishes manifest plus assets to the data repository feature branch.

## Current scientific limitations

- The AOI is an approximate bounding box and should be refined against authoritative crater geometry before interpreting local measurements.
- Processing is first-pass. Cloud masks and radiometric handling need independent scientific review.
- Difference rasters are experimental pixel-value differences, **not validated environmental-change measurements**.
- Sentinel-1 VV backscatter is not a thermal measurement.
- FIRMS VIIRS/MODIS detections are coarse-resolution point detections, not calibrated crater-temperature measurements. An empty feed is reported as `no_detections`, not as evidence that the crater is inactive.
- Landsat ST_B10 provides an atmospheric-corrected land-surface-temperature product in Kelvin at 30 m where the source scene contains valid ST data. It is not a direct measurement of the flame, subsurface gas, or crater-core temperature.
- Raster assets are AOI subsets, not complete satellite scenes.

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
