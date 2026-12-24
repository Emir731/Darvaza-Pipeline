# Darvaza Pipeline

Private automation repository for discovering, processing, validating and publishing satellite observations around the Darvaza gas crater and the wider geography of Turkmenistan.

## Automated workflow

The central GitHub Actions workflow runs daily at 05:17 UTC. It discovers Landsat Collection 2 Level-2, Sentinel-1 GRD/RTC and Sentinel-2 L2A acquisitions; retrieves NASA FIRMS VIIRS/MODIS active-fire detection CSVs when configured; downloads and merges the canonical Hugging Face dataset; validates the manifest and runs unit tests; processes unprocessed historical and new scenes; then publishes the manifest and referenced assets.

A full historical satellite catalogue backfill is triggered by a `[full-archive]` push or the workflow's manual `full_archive` input. FIRMS hotspot CSV retrieval is deliberately bounded to the latest 90 available days per full-archive pass because NASA's Area API permits only five days per request and imposes transaction limits; older FIRMS periods require separately controlled batches. Processing stages scan the historical window, skip scene IDs already published and can continue a bounded backlog on later scheduled runs. The per-stage batch limit is 1,000 scenes; provider availability, valid assets, runner time and storage determine how many complete in an individual run.

## Actual processing scope

| Source | Current output | Status and limits |
|---|---|---|
| Landsat 4-9 Collection 2 Level-2 | AOI-clipped NDVI, NDMI and MNDWI previews/COGs; surface-temperature previews/COGs where ST assets are available; exploratory before/after screening | QA_PIXEL bits 0-5 are masked. Landsat 8/9 use ST_B10; Landsat 4-7 use ST_B6. Surface temperature is not flame or crater-core temperature. |
| Sentinel-1 RTC | AOI-clipped VV and VH backscatter in dB, VH–VV ratio, previews and COGs | Input is already radiometric terrain corrected upstream by Planetary Computer. Local products are exploratory, not independent geological validation. |
| Sentinel-2 L2A | B04 red and B08 NIR surface-reflectance COGs, NDVI COGs, candidate segmentation masks, consensus previews and GeoJSON candidate outlines | Reflectance is scaled by 0.0001; candidates are not a verified crater rim or validated area. |
| Sentinel-1 GRD | Catalogue observations and acquisition metadata | Raw GRD download, calibration, speckle filtering and terrain correction are not performed by this pipeline. |
| VIIRS / MODIS FIRMS | Active-fire/hotspot detection CSV records; up to 90 available days per full-archive pass | Point detections are not calibrated thermal rasters or crater-temperature estimates. Older periods need separate rate-limited batches. |
| National geography | Published 12-module catalogue and referenced geography assets | Each layer carries provider, resolution, temporal coverage, licence and scientific limitations. |

The pipeline distinguishes catalogue discovery from raster processing. It never marks a catalogue-only record as processed. Products remain exploratory until independent reference data and review establish validation. Missing observations are not interpolated into measurements.

## Data publication

- Public Hugging Face dataset: `drake31/darvaza-watch-data`
- Live website: https://emir731.github.io/Darvaza-Data/
- Frontend/data repository: https://github.com/Emir731/Darvaza-Data
- Required GitHub Actions secret: `HF_TOKEN`, with write access to the dataset repository.
- Optional secret: `FIRMS_MAP_KEY`, for NASA FIRMS detection feeds.

Provider OAuth credentials are not currently used for public STAC catalogue searches. Do not describe Sentinel-1 GRD as processed until a dedicated raw-GRD processing stage is implemented.

## Automatic Hugging Face archive layout

Every locally available satellite asset is routed automatically into this deterministic hierarchy:

```text
satellites/
  landsat/
    2026/
      11/
        landsat-processing/
        ...
  sentinel-1/
    2026/
      11/
        ...
  sentinel-2/
    2026/
      11/
        ...
  viirs/
    2026/
      11/
        firms/
        ...
  modis/
    2026/
      11/
        firms/
        ...
```

The publisher classifies an asset from its observation's `source_id` and `acquired_at`, not from a manually maintained file list. It uses scene identifiers or dated filenames only as a fallback. If a mission or acquisition date cannot be established reliably, the asset goes into `unclassified/undated/undated/` rather than being assigned a guessed date. Product-family subfolders are retained beneath each month to avoid filename collisions.

This routing runs on every scheduled and event-triggered publication. It is idempotent: already-organized `satellites/<mission>/<year>/<month>/` paths stay unchanged. Historical paths in the dataset are not deleted; newly published or locally available assets are added under the organized hierarchy and manifest/catalogue references are rewritten to their new locations. Geography catalogue assets remain in their separate geography archive.

## Reproducibility and quality controls

- Manifest schema and asset references are validated before publication.
- Historical observations, processing fields, quality flags, pipeline runs and time-series products are retained across incremental discovery updates.
- COG outputs are checked for Cloud Optimized GeoTIFF layout, CRS, nodata and product tags.
- Raster processors record acquisition time, scene IDs, processing versions, pixel validity and scientific caveats.
- Tests cover QA masks, spectral indices, temperature scaling, RTC backscatter conversion, candidate segmentation, merge preservation, provenance and publication contracts.

## Local run

```bash
python -m pip install -r requirements.txt
python scripts/discover_scenes.py
python scripts/validate_manifest.py build/manifest.json
python -m unittest discover -s tests -v
```

## Security and storage

- Never commit tokens, API keys, passwords or `.env` files.
- Keep provider credentials in GitHub Actions Secrets.
- Do not commit raw satellite scenes or large raster assets to Git.
- Publish generated COGs, previews and masks to Hugging Face; keep GitHub as the code, workflow and small control plane.
- Every published observation includes scene/source identifiers and provenance.

## National geography platform

The project integrates 12 geography modules: topography, desertification, rivers, groundwater/surface water, land cover, geology, 3D elevation, Caspian coast, climate, geographic change, temperature and Darvaza Watch.

The machine-readable catalogue is maintained in the data repository and mirrored to Hugging Face. It records provider, spatial resolution, temporal coverage, licence and limitations. A catalogue entry is not proof of independent scientific validation.
