#!/usr/bin/env python3
"""Publish manifest-referenced assets and the national geography catalogue to Hugging Face."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time
from pathlib import Path, PurePosixPath

from huggingface_hub import HfApi

MAX_ATTEMPTS = 6  # initial attempt plus five retries
ASSET_PREFIXES = ("assets/", "geography/assets/")

DATASET_CARD = """---
task_categories:
- image-segmentation
tags:
- earth-observation
- remote-sensing
- geospatial
- landsat
- sentinel-1
- sentinel-2
- turkmenistan
pretty_name: Darvaza Watch and Turkmenistan Geographic Dataset
---

# Darvaza Watch — Turkmenistan Geographic Dataset

Public geospatial observations, derived exploratory products and a machine-readable
catalogue of the national geography modules for Turkmenistan.

## Contents

- manifest.json: crater-centred observations, provenance and relative asset paths.
- assets/: only raster previews, COGs, masks and supporting files referenced by
  the published manifest.
- geography/catalog.json: the 12-module national geography catalogue, dataset
  provenance, spatial/temporal resolution and scientific limitations.
- geography/assets/: only national-geography files explicitly referenced by
  the geography catalogue.

## Data sources and attribution

Sources include USGS/NASA Landsat, Copernicus Sentinel missions, NASA FIRMS,
Copernicus DEM, ESA WorldCover, HydroSHEDS, OpenStreetMap, JRC Global Surface Water,
GRACE/GRACE-FO and ERA5-Land. OpenStreetMap-derived waterways are distributed under
ODbL and require attribution to © OpenStreetMap contributors. Individual products
retain their own licences and attribution rules; see the geography catalogue before reuse.

## Published processing

Landsat Collection 2 Level-2 products include QA-screened optical indices and, where available, surface-temperature COGs. Sentinel-1 RTC products include clipped VV/VH backscatter and ratio products. Sentinel-2 outputs are exploratory candidate masks with validation metadata. Raw Sentinel-1 GRD remains catalogue-only.

## Scientific limitations

The manifest distinguishes catalogue-only observations from published derived raster
products. Products marked exploratory or not independently validated must not be interpreted as verified crater boundaries,
direct crater-core temperature measurements or definitive causal change.
GRACE/GRACE-FO measure total terrestrial water storage at coarse spatial scales;
they are not direct local groundwater measurements. Sentinel-2 MSI is optical and
has no thermal infrared band.

## Reproducibility

Pipeline: https://github.com/Emir731/Darvaza-Pipeline
Website: https://emir731.github.io/Darvaza-Data/
The manifest and geography catalogue are the source of truth for published paths,
processing status, provenance and limitations.
"""


def retry(label, operation):
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return operation()
        except Exception as exc:
            last_error = exc
            print(f"{label} failed ({attempt}/{MAX_ATTEMPTS}): {type(exc).__name__}: {exc}")
            if attempt < MAX_ATTEMPTS:
                time.sleep(min(2 ** (attempt - 1), 16))
    raise RuntimeError(f"{label} failed after {MAX_ATTEMPTS} attempts") from last_error


def collect_asset_paths(value, found: set[str]) -> None:
    if isinstance(value, str):
        if value.startswith(ASSET_PREFIXES):
            path = PurePosixPath(value)
            if path.is_absolute() or ".." in path.parts or "\\" in value:
                raise ValueError(f"Unsafe manifest/catalogue asset path: {value}")
            found.add(path.as_posix())
    elif isinstance(value, list):
        for item in value:
            collect_asset_paths(item, found)
    elif isinstance(value, dict):
        for item in value.values():
            collect_asset_paths(item, found)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", type=Path, required=True,
                        help="Central data checkout containing manifest.json and optional geography/")
    parser.add_argument("--repo-id", default=os.getenv("HF_DATASET_REPO", "drake31/darvaza-watch-data"))
    parser.add_argument("--commit-message", default="data: sync Darvaza Watch and geography products")
    args = parser.parse_args()

    token = os.getenv("HF_TOKEN")
    if not token:
        raise SystemExit("HF_TOKEN is required; add it as a GitHub Actions secret.")

    root = args.folder.resolve()
    manifest = root / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"Missing manifest: {manifest}")

    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    referenced: set[str] = set()
    collect_asset_paths(manifest_data, referenced)

    geography_catalog = root / "geography" / "catalog.json"
    geography_data = None
    if geography_catalog.is_file():
        geography_data = json.loads(geography_catalog.read_text(encoding="utf-8"))
        collect_asset_paths(geography_data, referenced)

    api = HfApi(token=token)
    info = retry("Check dataset visibility",
                 lambda: api.repo_info(repo_id=args.repo_id, repo_type="dataset"))
    if info.private:
        raise SystemExit("The target Hugging Face dataset must be public.")

    remote_files = retry("List existing dataset files",
                         lambda: api.list_repo_files(repo_id=args.repo_id, repo_type="dataset"))
    remote_file_set = set(remote_files)

    with tempfile.TemporaryDirectory(prefix="darvaza-hf-") as temp:
        stage = Path(temp)
        shutil.copy2(manifest, stage / "manifest.json")
        if geography_data is not None:
            (stage / "geography").mkdir(parents=True, exist_ok=True)
            shutil.copy2(geography_catalog, stage / "geography" / "catalog.json")
        elif "geography/catalog.json" in remote_file_set:
            print("Keeping existing remote geography/catalog.json; no local replacement supplied.")

        staged_assets = 0
        retained_remote_assets = 0
        for relative in sorted(referenced):
            source = (root / relative).resolve()
            allowed_root = root / ("geography/assets" if relative.startswith("geography/assets/") else "assets")
            allowed_root = allowed_root.resolve()
            if allowed_root not in source.parents:
                raise SystemExit(f"Unsafe asset path: {relative}")
            if not source.is_file():
                if relative in remote_file_set:
                    retained_remote_assets += 1
                    print(f"Keeping existing Hugging Face asset: {relative}")
                    continue
                raise SystemExit(f"Referenced asset missing locally and remotely: {relative}")
            destination = stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            staged_assets += 1

        (stage / "README.md").write_text(DATASET_CARD, encoding="utf-8")
        stale_assets = sorted(
            name for name in remote_files
            if (
                name.startswith("assets/") and name not in referenced
            ) or (
                geography_data is not None
                and name.startswith("geography/assets/")
                and name not in referenced
            )
        )

        # Publish the new manifest/catalogue first. Only remove stale assets after
        # the new references are safely committed, so a failed upload cannot break
        # the currently live website.
        result = retry("Upload dataset snapshot", lambda: api.upload_folder(
            repo_id=args.repo_id, repo_type="dataset", folder_path=str(stage),
            path_in_repo="", commit_message=args.commit_message,
            ignore_patterns=[".git/**", ".cache/**"],
        ))
        if stale_assets:
            retry("Remove unreferenced public assets", lambda: api.delete_files(
                repo_id=args.repo_id, delete_patterns=stale_assets, repo_type="dataset",
                commit_message="data: remove assets not referenced by published catalogues",
            ))
            print(f"Removed {len(stale_assets)} unreferenced asset(s) after publishing.")
        print(f"Published {staged_assets} local assets; retained {retained_remote_assets} remote assets.")
        print(f"Geography catalogue: {'published' if geography_data is not None else 'unchanged/not present'}")
        print(f"Repository: https://huggingface.co/datasets/{args.repo_id}")
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
