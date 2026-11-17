# Public manifest schema (v1)

The website consumes one JSON document named `manifest.json` from the central data repository. It validates this document with Zod before rendering.

## Top-level fields

- `schema_version`: semantic version matching `1.x.y`.
- `generated_at`: ISO-8601 UTC timestamp or null.
- `is_sample`: false for a generated discovery manifest; true only for fixtures.
- `aoi`: AOI identity, WGS84 center and bbox, CRS.
- `sources`: provider/instrument catalogue and runtime connection status.
- `observations`: individual scene or explicitly labelled FIRMS detection-day records.
- `before_after_pairs`, `change_products`: same-sensor, same-product, grid-aligned experimental pixel-difference products. They are not scientifically validated environmental-change measurements.
- `pipeline_runs`: stage, status, counts and errors.
- `time_series`: null until a validated product produces a time series.

## Observation

Each observation includes `id`, `source_id`, `scene_id`, `acquired_at`, `processed_at`, `processing_version`, cloud and valid-pixel percentages (nullable), CRS, native resolution, quality flags, assets, and provenance.

A catalogue-discovered scene has `processed_at: null`, processing version `catalogue-discovery/0.1`, and a `DISCOVERY_ONLY` quality flag. A raster-processed scene has a non-null `processed_at`, a processing version, valid-pixel percentage, a `products` array, and a `PROCESSED_RASTER` flag. Each product entry reports its name, units, valid-pixel percentage and output grid resolution. Raster processing is first-pass and does not imply independent scientific validation.

Landsat 8/9 scenes may publish both MNDWI and `SURFACE_TEMPERATURE`. The temperature product uses the USGS Collection 2 ST_B10 scale factor (0.00341802) and additive offset (149 K), rejects invalid DN values, and applies the QA_PIXEL clear-sky mask. The output is generated on a 100 m grid to reflect the TIRS native thermal resolution. It represents land-surface temperature, not flame, subsurface-gas, or crater-core temperature. Scenes without valid ST_B10 data may still publish optical products.

FIRMS records are daily point-detection CSVs stored as `metadata` assets. Their quality flag states that they are not a calibrated thermal raster. They must never be interpreted as crater temperature. A successful query returning no rows is represented as source status `no_detections`; missing credentials use `not_configured`.

## Asset roles

Supported roles: `thumbnail`, `preview`, `cog`, `mask`, `change`, `metadata`. Asset hrefs may be absolute URLs or paths relative to the manifest URL. Full rasters should be Cloud Optimized GeoTIFFs in external object storage; the browser should fetch previews only.

## Provenance

Every observation carries the pipeline repository URL, commit SHA, Actions run ID, processing version, input scene IDs, software versions, and publication timestamp. Null values are used when a field is genuinely unavailable.

## Scientific constraints

- Sentinel-2 MSI is multispectral optical imagery; it has no thermal infrared band.
- Landsat TIRS ST_B10 surface temperature is processed at 100 m native thermal resolution; VIIRS and MODIS FIRMS detections are coarse-resolution point observations.
- The Darvaza crater is much smaller than many thermal pixels. Mixed-pixel effects prevent direct interpretation as crater temperature.
- Optical change requires cloud/shadow masking and season/date matching.
- SAR change requires calibration, terrain handling, speckle-aware comparison and co-registration.
- Current difference products are exploratory pixel-value differences only. No physical-change metric, crater-temperature estimate, or forecast is published.


`aoi.geometry` contains the configured GeoJSON Polygon in EPSG:4326. `aoi.bbox` is only the discovery envelope; raster products are pixel-masked to the polygon itself.
