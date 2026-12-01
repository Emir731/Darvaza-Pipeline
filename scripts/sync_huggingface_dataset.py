#!/usr/bin/env python3
"""Publish only manifest-referenced Darvaza Watch assets to a Hugging Face dataset."""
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
pretty_name: Darvaza Watch Earth Observation Dataset
---

# Darvaza Watch — Earth Observation Dataset

Public geospatial observations and derived exploratory products for the Darvaza
gas crater in Turkmenistan.

## Contents

- `manifest.json`: machine-readable catalogue, provenance, processing status,
  and relative asset paths.
- `assets/`: only the previews, Cloud Optimized GeoTIFFs (COGs), masks, and
  supporting files explicitly referenced by the published manifest.

## Data sources and attribution

The project discovers and processes observations from USGS/NASA Landsat,
Copernicus Sentinel missions, Microsoft Planetary Computer, and NASA FIRMS.
Each observation's manifest entry records its source, acquisition date,
processing status, and provenance where available. Upstream datasets retain
their respective provider terms and attribution requirements; consult those
providers' terms before redistribution or reuse.

## Scientific limitations

Catalogue discovery is not raster processing. Products marked exploratory or
not independently validated must not be interpreted as verified crater
boundaries, direct crater-temperature measurements, or definitive causal
change. Sentinel-2 MSI is optical and has no thermal infrared band. FIRMS
hotspot detections are not a calibrated thermal raster.

## Reproducibility

Pipeline source: https://github.com/Emir731/Darvaza-Pipeline
Website: https://emir731.github.io/Darvaza-Data/

The manifest is the source of truth for file paths and processing metadata.
Relative asset links are resolved against the manifest URL.
"""


def retry(label, operation):
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return operation()
        except Exception as exc:  # transient Hub/network failures are retried
            last_error = exc
            print(f"{label} failed ({attempt}/{MAX_ATTEMPTS}): {type(exc).__name__}: {exc}")
            if attempt < MAX_ATTEMPTS:
                time.sleep(min(2 ** (attempt - 1), 16))
    raise RuntimeError(f"{label} failed after {MAX_ATTEMPTS} attempts") from last_error


def collect_asset_paths(value, found: set[str]) -> None:
    if isinstance(value, str):
        if value.startswith("assets/"):
            path = PurePosixPath(value)
            if path.is_absolute() or ".." in path.parts or "\\" in value:
                raise ValueError(f"Unsafe manifest asset path: {value}")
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
                        help="Central data checkout containing manifest.json and assets/")
    parser.add_argument("--repo-id", default=os.getenv(
        "HF_DATASET_REPO", "drake31/darvaza-watch-data"))
    parser.add_argument("--commit-message", default="data: sync Darvaza Watch products")
    args = parser.parse_args()

    token = os.getenv("HF_TOKEN")
    if not token:
        raise SystemExit("HF_TOKEN is required; add it as a GitHub Actions secret.")

    root = args.folder.resolve()
    manifest = root / "manifest.json"
    assets_root = (root / "assets").resolve()
    if not manifest.is_file():
        raise SystemExit(f"Missing manifest: {manifest}")
    if not assets_root.is_dir():
        raise SystemExit(f"Missing assets directory: {assets_root}")

    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    referenced: set[str] = set()
    collect_asset_paths(manifest_data, referenced)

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
        staged_assets = 0
        retained_remote_assets = 0
        for relative in sorted(referenced):
            source = (root / relative).resolve()
            if assets_root not in source.parents:
                raise SystemExit(f"Unsafe manifest asset path: {relative}")
            if not source.is_file():
                if relative in remote_file_set:
                    retained_remote_assets += 1
                    print(f"Keeping existing Hugging Face asset: {relative}")
                    continue
                raise SystemExit(
                    f"Manifest references an asset missing both locally and on Hugging Face: {relative}"
                )
            destination = stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            staged_assets += 1
        (stage / "README.md").write_text(DATASET_CARD, encoding="utf-8")

        stale_assets = sorted(
            name for name in remote_files
            if name.startswith("assets/") and name not in referenced
        )
        if stale_assets:
            retry("Remove unreferenced public assets", lambda: api.delete_files(
                repo_id=args.repo_id,
                delete_patterns=stale_assets,
                repo_type="dataset",
                commit_message="data: remove assets not referenced by manifest",
            ))
            print(f"Removed {len(stale_assets)} unreferenced asset(s).")

        result = retry("Upload dataset snapshot", lambda: api.upload_folder(
            repo_id=args.repo_id,
            repo_type="dataset",
            folder_path=str(stage),
            path_in_repo="",
            commit_message=args.commit_message,
            ignore_patterns=[".git/**", ".cache/**"],
        ))
        print(
            f"Published {staged_assets} local assets and retained "
            f"{retained_remote_assets} existing Hugging Face assets: {result}"
        )
        print(f"Repository: https://huggingface.co/datasets/{args.repo_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
