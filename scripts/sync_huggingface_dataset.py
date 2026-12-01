#!/usr/bin/env python3
"""Publish the current Darvaza Watch manifest and assets to a Hugging Face dataset repo.

The GitHub repository remains the pipeline's small metadata/control copy. Binary
products are mirrored to Hugging Face so the website can fetch them without
depending on GitHub Actions artifact retention.
"""
from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from pathlib import Path

from huggingface_hub import HfApi


DATASET_CARD = """---
license: other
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
- `assets/`: preview images, Cloud Optimized GeoTIFFs (COGs), masks, and
  supporting geospatial products produced by the Darvaza Watch pipeline.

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
    assets = root / "assets"
    if not manifest.is_file():
        raise SystemExit(f"Missing manifest: {manifest}")
    if not assets.is_dir():
        raise SystemExit(f"Missing assets directory: {assets}")

    with tempfile.TemporaryDirectory(prefix="darvaza-hf-") as temp:
        stage = Path(temp)
        shutil.copy2(manifest, stage / "manifest.json")
        shutil.copytree(assets, stage / "assets", dirs_exist_ok=True)
        (stage / "README.md").write_text(DATASET_CARD, encoding="utf-8")

        api = HfApi(token=token)
        info = api.repo_info(repo_id=args.repo_id, repo_type="dataset")
        if info.private:
            raise SystemExit("The target Hugging Face dataset must be public.")
        result = api.upload_folder(
            repo_id=args.repo_id,
            repo_type="dataset",
            folder_path=str(stage),
            path_in_repo="",
            commit_message=args.commit_message,
            ignore_patterns=[".git/**", ".cache/**"],
        )
        print(f"Published dataset snapshot: {result}")
        print(f"Repository: https://huggingface.co/datasets/{args.repo_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
