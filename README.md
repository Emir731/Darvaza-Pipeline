# Darvaza Pipeline

Private automation repository for the Darvaza Watch satellite-data pipeline.

## Security

- Never commit API keys, access tokens, passwords, or local `.env` files.
- Store credentials as GitHub Actions repository secrets.
- Workflows must never print secret values.
- Public outputs belong in the separate Darvaza data repository, not here.

## Planned data sources

| Source | Access | Purpose |
|---|---|---|
| Landsat 8/9 | Public STAC / cloud-hosted Collection 2 | Optical and thermal observations |
| Sentinel-1 | Copernicus Data Space | SAR observations |
| Sentinel-2 | Copernicus Data Space | Optical observations |
| VIIRS / MODIS | NASA Earthdata / LAADS | Thermal and fire products |
| NASA FIRMS | MAP_KEY API | Active-fire detections |

## Required repository secrets

- `EARTHDATA_TOKEN`
- `CDSE_CLIENT_ID`
- `CDSE_CLIENT_SECRET`
- `FIRMS_MAP_KEY`

The first workflow will only check whether credentials are configured and validate authentication without downloading large imagery.

## Status

Scaffold stage. No satellite scenes have been downloaded or analyzed by this repository yet.
