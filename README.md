# Darvaza Pipeline

Private automation repository for discovering and publishing satellite observations around the Darvaza gas crater and the wider geography of Turkmenistan.

## Current automation

The GitHub Actions discovery workflow runs daily at 05:17 UTC and can also be started manually. Its manual `days_back` input now accepts up to 20,000 days (subject to provider catalogue availability and pagination), so the historical catalogue can be populated before raster backfills. The daily schedule remains a recent-window discovery to keep routine runs bounded. Landsat and Sentinel-1 RTC raster processing now run weekly over a 45-day rolling window, and Sentinel-2 candidate segmentation runs monthly over a 60-day rolling window; these schedules process up to 1,000 distinct scenes per run, subject to provider availability and Actions runtime. The overlap is intentional so a temporarily failed run can catch up on recently missed acquisitions.

Historical raster processing is also available through the Landsat, Sentinel-1 RTC and Sentinel-2 segmentation workflow-dispatch inputs. Manual backfills accept up to 20,000 days and up to 1,000 candidate scenes per run. The processors now retain distinct acquisitions rather than intentionally reducing Landsat/Sentinel-1 to one scene per month/orbit-month. This is a bounded batch, not a guarantee that every provider archive fits in one run; inspect each report's discovered/selected/processed/failed counts and repeat date windows for any remaining backlog.

1. Searches Microsoft Planetary Computer for Landsat Collection 2 Level-2 scenes.
2. Searches Copernicus Data Space STAC for Sentinel-1 GRD and Sentinel-2 L2A scenes.
3. Optionally retrieves recent VIIRS and MODIS active-fire point detections from NASA FIRMS.
4. Creates a manifest compatible with the Darvaza Watch frontend.
5. Validates the manifest and uploads it with any small FIRMS CSV metadata as a workflow artifact.
6. Publishes the manifest to a separate central data repository when the publishing settings are configured.

**Scientific limitation:** this is discovery and metadata retrieval only. It does not yet download/calibrate full raster scenes, co-register images, create cloud/shadow masks, produce COGs, calculate change maps, or validate change products. The generated manifest records this honestly: `processed_at` is null, `scenes_published` is zero, and change products/time series remain empty. Do not present discovered scenes as processed imagery.

## Required setup for automatic public website feed

Create a separate central data repository (for example `Emir731/Darvaza-Data`) and make it public if the website needs unauthenticated access to its raw manifest. Then open **Settings → Secrets and variables → Actions** in this private pipeline repository and add:

- Repository variable `DATA_REPOSITORY`: central repository in `owner/name` format.
- Repository secret `DATA_REPO_TOKEN`: fine-grained token with Contents: Read and write access to that central repository only.
- Repository secret `HF_TOKEN`: a Hugging Face write token restricted to the public dataset `drake31/darvaza-watch-data`.

When `HF_TOKEN` is present, each publishing workflow mirrors the manifest and current assets to Hugging Face. It then commits only the small manifest to the GitHub data repository, avoiding continued growth of GitHub's binary asset history. Until the initial Hugging Face migration is verified, the website continues to use its existing GitHub data feed. If `HF_TOKEN` is absent, the publisher retains the legacy GitHub asset publishing behavior.

Optional:
- Secret `FIRMS_MAP_KEY`: free NASA FIRMS MAP_KEY. Without it, VIIRS/MODIS FIRMS detection retrieval is skipped while Landsat and Sentinel catalogue searches continue.

The separate `Provider credentials check` workflow is a diagnostic only. CDSE OAuth and NASA Earthdata credentials are not yet used for catalogue discovery. They will be needed when authenticated full-product downloads are implemented.

## Data sources

| Source | Discovery | Current processing |
|---|---|---|
| Landsat 8/9 | Public Planetary Computer STAC | Discovery only |
| Sentinel-1 | Copernicus Data Space STAC | Discovery only; OAuth required for protected product downloads |
| Sentinel-2 | Copernicus Data Space STAC | Discovery only; OAuth required for protected product downloads |
| VIIRS | Optional FIRMS NRT point detections | Hotspot CSV only, not a thermal raster |
| MODIS | Optional FIRMS NRT point detections | Hotspot CSV only, not a thermal raster |

Authentication is provider-specific; Earthdata Login is not universal. Sentinel-2 MSI is optical and has no thermal infrared sensor. FIRMS hotspot detections are not a substitute for calibrated thermal imagery or a crater-temperature estimate.

## Local run

```bash
python -m pip install -r requirements.txt
python scripts/discover_scenes.py
python scripts/validate_manifest.py build/manifest.json
python -m unittest discover -s tests -v
```

Environment variables: `DAYS_BACK` (7–730, default 180), `STAC_LIMIT` (1–500, default 100), `FIRMS_MAP_KEY`, `MANIFEST_OUTPUT`, and `ASSET_OUTPUT`.

## Website integration

The website reads only the central repository's `manifest.json` through `VITE_DATA_MANIFEST_URL`. It must not call satellite providers directly or contain provider credentials. Relative asset links resolve from the manifest directory. See [docs/manifest-schema.md](docs/manifest-schema.md).

## Security and storage

- Never commit API keys, tokens, passwords, or `.env` files.
- Store credentials only in GitHub Actions secrets.
- The workflow never prints credential values or embeds the FIRMS key in public output.
- Do not commit raw satellite scenes or large rasters to Git. Derived public products are mirrored to the Hugging Face dataset repository; GitHub remains the small manifest/control copy.
- Every observation carries scene/source identifiers and provenance.


## National geography platform

The project is expanding into one integrated Turkmenistan geography explorer with 12 modules:

1. Topographic Explorer
2. Desertification Mapping
3. River & Water Network
4. Groundwater & Surface Water
5. Land Cover Map
6. Geological Explorer
7. Elevation 3D Map
8. Caspian Coastal Geography
9. Climate Geography
10. Geographic Change Detection
11. Temperature Explorer
12. Darvaza Watch

The machine-readable catalogue lives at `geography/catalog.json` in the central data repository and is mirrored to the public Hugging Face dataset. It records each dataset's provider, resolution, temporal coverage, licence and limitations. A module remains marked planned or partial until its actual data products are published and validated; catalogue metadata is not evidence that a raster layer is ready.

### Candidate data sources and scientific constraints

| Module | Candidate source | Important constraint |
|---|---|---|
| Topography / 3D elevation | Copernicus DEM GLO-30 / GLO-90 | GLO-30 access and coverage must be verified; one shared DEM should power both modules. |
| Desertification | Landsat, Sentinel-2, MODIS vegetation indices | Season, cloud, shadow, soil background and sensor differences must be controlled. |
| Rivers | HydroSHEDS HydroRIVERS / HydroBASINS, OpenStreetMap | Validate local names, canals and connectivity; preserve ODbL attribution for OSM. |
| Groundwater / surface water | JRC Global Surface Water, GRACE / GRACE-FO | GRACE measures total water storage at coarse scales, not local groundwater directly. |
| Land cover | ESA WorldCover, MODIS MCD12Q1 | WorldCover 2020 and 2021 use different algorithm versions; do not treat their raw difference as pure change. |
| Geology | OneGeology and documented regional datasets | Verify coverage, map scale, licence and fault-data completeness before publication. |
| Caspian coast | Landsat and JRC Global Surface Water | Water level, season, turbidity, clouds and registration affect shoreline comparisons. |
| Climate | ERA5-Land | Approximately 9 km native resolution; reanalysis is not a station measurement. |
| Geographic change | Landsat, Sentinel-1 and Sentinel-2 | Require co-registration, valid-pixel masks, uncertainty notes and independent checks. |
| Temperature | Landsat ST_B10, MODIS LST, ERA5-Land | Surface temperature is not flame/core temperature; thermal pixels may be mixed. |
| Darvaza Watch | Existing crater-centred data pipeline | Segmentation candidates remain unverified until independent reference validation. |

### Storage and publication strategy

Storage is not capped at an arbitrary 20 GB. The pipeline should publish only useful, traceable products; reuse common source tiles; keep one copy of shared DEM inputs; generate overviews/previews; avoid committing raw scenes to Git; and remove only assets proven to be unreferenced by the current manifest/catalogue. Hugging Face dataset Git history is versioned, so frequent large binary rewrites should be avoided. Mutable temporary processing output belongs in short-retention Actions artifacts or an appropriate object-storage bucket, not in the public dataset history.

The publisher now supports both the existing crater manifest/assets and the national geography catalogue plus explicitly referenced geography assets. It preserves remote assets that are referenced but not present in the current checkout, and fails safely when a referenced file is missing both locally and remotely.

### Scientific data availability

The first catalogue is a source/provenance register, not a claim that all 12 analytical layers are already computed. Groundwater, detailed geology and some historical layers may have limited Turkmenistan-specific coverage. Missing data must remain visibly unavailable rather than being inferred and shown as an observation.
