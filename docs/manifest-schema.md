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

A catalogue-discovered scene has `processed_at: null`, processing version `catalogue-discovery/0.1`, and a `DISCOVERY_ONLY` quality flag. A raster-processed scene has a non-null `processed_at`, a processing version, valid-pixel percentage and `PROCESSED_RASTER` flag. Raster processing is first-pass and does not imply independent scientific validation.

FIRMS records are daily point-detection CSVs stored as `metadata` assets. Their quality flag states that they are not a calibrated thermal raster. They must never be interpreted as crater temperature. A successful query returning no rows is represented as source status `no_detections`; missing credentials use `not_configured`.

## Asset roles

Supported roles: `thumbnail`, `preview`, `cog`, `mask`, `change`, `metadata`. Asset hrefs may be absolute URLs or paths relative to the manifest URL. Full rasters should be Cloud Optimized GeoTIFFs in external object storage; the browser should fetch previews only.

## Provenance

Every observation carries the pipeline repository URL, commit SHA, Actions run ID, processing version, input scene IDs, software versions, and publication timestamp. Null values are used when a field is genuinely unavailable.

## Scientific constraints

- Sentinel-2 MSI is multispectral optical imagery; it has no thermal infrared band.
- Landsat TIRS, VIIRS and MODIS thermal observations have different native spatial resolutions.
- The Darvaza crater is much smaller than many thermal pixels. Mixed-pixel effects prevent direct interpretation as crater temperature.
- Optical change requires cloud/shadow masking and season/date matching.
- SAR change requires calibration, terrain handling, speckle-aware comparison and co-registration.
- Current difference products are exploratory pixel-value differences only. No physical-change metric, crater-temperature estimate, or forecast is published.
