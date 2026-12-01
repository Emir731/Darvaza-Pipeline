# Darvaza Pipeline

Private automation repository for discovering and publishing satellite observations around the Darvaza gas crater.

## Current automation

The GitHub Actions workflow runs daily at 05:17 UTC and can also be started manually. It currently:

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
