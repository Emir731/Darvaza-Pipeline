# Public manifest schema (v1)

The website consumes one JSON document named `manifest.json` from the central data repository. It validates this document with Zod before rendering.

## Top-level fields

- `schema_version`: semantic version matching `1.x.y`.
- `generated_at`: ISO-8601 UTC timestamp or null.
- `is_sample`: false for a generated discovery manifest; true only for fixtures.
- `aoi`: AOI identity, WGS84 center and bbox, CRS.
- `sources`: provider/instrument catalogue and runtime connection status.
- `observations`: individual scene or explicitly labelled FIRMS detection-day records.
- `before_after_pairs`, `change_products`: empty until validated raster analysis exists.
- `pipeline_runs`: stage, status, counts and errors.
- `time_series`: null until a validated product produces a time series.

## Observation

Each observation includes `id`, `source_id`, `scene_id`, `acquired_at`, `processed_at`, `processing_version`, cloud and valid-pixel percentages (nullable), CRS, native resolution, quality flags, assets, and provenance.

STAC-discovered observations also preserve optional `geometry` (the source STAC item's WGS84 GeoJSON geometry) and `bbox` (`[west, south, east, north]` in WGS84, when supplied and valid). The website draws the exact scene geometry when available and uses the bbox only as an explicitly approximate extent fallback. Missing geometry is left unmapped; the crater AOI is never substituted for a scene footprint.

A catalogue-discovered scene has `processed_at: null`, processing version `catalogue-discovery/0.1`, and a `DISCOVERY_ONLY` quality flag. It must not be presented as a processed or analysed scene.

FIRMS records are daily point-detection CSVs stored as `metadata` assets. Their quality flag states that they are not a calibrated thermal raster. They must never be interpreted as crater temperature.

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
- No change product or numerical metric may be published without a documented method, valid-pixel mask, uncertainty note and independent validation.
