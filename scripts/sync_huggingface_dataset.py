#!/usr/bin/env python3
"""Publish a non-destructive, directory-sharded Hugging Face dataset snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path, PurePosixPath

from huggingface_hub import HfApi

MAX_ATTEMPTS = 6
ASSET_PREFIXES = ("assets/", "geography/assets/", "assets-sharded/", "geography-assets-sharded/")
SHARD_MARKER = "_shards"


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
- assets/: historical asset paths retained as-is; no historical file is deleted.
- assets-sharded/: new and locally available raster products in bounded hash buckets.
- geography/catalog.json: the 12-module national geography catalogue.
- geography/assets/: historical geography asset paths retained as-is.
- geography-assets-sharded/: new geography assets in bounded hash buckets.

## Data sources and attribution

Sources include USGS/NASA Landsat, Copernicus Sentinel missions, NASA FIRMS,
Copernicus DEM, ESA WorldCover, HydroSHEDS, OpenStreetMap, JRC Global Surface Water,
GRACE/GRACE-FO and ERA5-Land. OpenStreetMap-derived waterways are distributed under
ODbL and require attribution to © OpenStreetMap contributors. Individual products
retain their own licences and attribution rules; see the geography catalogue before reuse.

## Published processing

Landsat Collection 2 Level-2 products include QA-screened optical indices and, where
available, surface-temperature COGs. Sentinel-1 RTC products include clipped VV/VH
backscatter and ratio products. Sentinel-2 outputs are exploratory candidate masks
with validation metadata. Raw Sentinel-1 GRD remains catalogue-only.

## Scientific limitations

The manifest distinguishes catalogue-only observations from published derived raster
products. Products marked exploratory or not independently validated must not be
interpreted as verified crater boundaries, direct crater-core temperature measurements
or definitive causal change. GRACE/GRACE-FO measure total terrestrial water storage at
coarse spatial scales; they are not direct local groundwater measurements.
Sentinel-2 MSI is optical and has no thermal infrared band.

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


def shard_asset_path(relative: str) -> str:
    """Place each asset under a stable 256-way shard without changing its filename."""
    path = PurePosixPath(relative)
    if relative.startswith(("assets-sharded/", "geography-assets-sharded/")):
        return path.as_posix()
    digest = hashlib.sha256(path.name.encode("utf-8")).hexdigest()[:2]
    if relative.startswith("geography/assets/"):
        tail = PurePosixPath(*path.parts[2:])
        return (PurePosixPath("geography-assets-sharded") / tail.parent / digest / tail.name).as_posix()
    if relative.startswith("assets/"):
        tail = PurePosixPath(*path.parts[1:])
        return (PurePosixPath("assets-sharded") / tail.parent / digest / tail.name).as_posix()
    return relative


def rewrite_asset_paths(value, replacements: dict[str, str]) -> None:
    if isinstance(value, dict):
        for key, item in list(value.items()):
            if isinstance(item, str) and item in replacements:
                value[key] = replacements[item]
            else:
                rewrite_asset_paths(item, replacements)
    elif isinstance(value, list):
        for item in value:
            rewrite_asset_paths(item, replacements)


def prune_missing_manifest_assets(value, root: Path, remote_files: set[str], missing: list[str]):
    """Drop only dangling manifest references; never delete or mutate remote files."""
    if isinstance(value, dict):
        href = value.get("href")
        if isinstance(href, str) and href.startswith(ASSET_PREFIXES):
            local = (root / href).is_file()
            if not local and href not in remote_files:
                missing.append(href)
                return None
        for key, item in list(value.items()):
            if isinstance(item, str) and item.startswith(ASSET_PREFIXES):
                if not (root / item).is_file() and item not in remote_files:
                    missing.append(item)
                    value.pop(key)
                    continue
            cleaned = prune_missing_manifest_assets(item, root, remote_files, missing)
            if cleaned is None and isinstance(item, (dict, list)):
                value.pop(key)
            else:
                value[key] = cleaned
        return value
    if isinstance(value, list):
        cleaned_items = []
        for item in value:
            cleaned = prune_missing_manifest_assets(item, root, remote_files, missing)
            if cleaned is not None:
                cleaned_items.append(cleaned)
        value[:] = cleaned_items
        return value
    return value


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
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"Missing manifest: {manifest_path}")

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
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

    # A previous publisher version may have left stale manifest references to
    # assets that are absent both locally and remotely. Remove only those dangling
    # references (never files), and make the omission visible in the run log.
    missing_manifest_assets: list[str] = []
    prune_missing_manifest_assets(manifest_data, root, remote_file_set, missing_manifest_assets)
    if missing_manifest_assets:
        print(
            f"WARNING: omitted {len(missing_manifest_assets)} dangling manifest asset "
            "reference(s); no files were deleted. First examples: "
            + ", ".join(sorted(set(missing_manifest_assets))[:8])
        )
    referenced = set()
    collect_asset_paths(manifest_data, referenced)
    if geography_data is not None:
        collect_asset_paths(geography_data, referenced)

    # Shard assets created or present locally in this run. Assets that exist only
    # remotely keep their current paths; the historical archive is not downloaded.
    replacements = {
        path: shard_asset_path(path) if (root / path).is_file() else path
        for path in referenced
    }
    rewrite_asset_paths(manifest_data, replacements)
    if geography_data is not None:
        rewrite_asset_paths(geography_data, replacements)

    with tempfile.TemporaryDirectory(prefix="darvaza-hf-") as temp:
        stage = Path(temp)
        (stage / "manifest.json").write_text(
            json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        if geography_data is not None:
            (stage / "geography").mkdir(parents=True, exist_ok=True)
            (stage / "geography" / "catalog.json").write_text(
                json.dumps(geography_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        elif "geography/catalog.json" in remote_file_set:
            print("Keeping existing remote geography/catalog.json; no local replacement supplied.")

        staged_assets = 0
        retained_remote_assets = 0
        migrated_assets = 0
        for old_relative, new_relative in sorted(replacements.items()):
            # If a path was already sharded, no rewrite or duplicate is needed.
            source = (root / old_relative).resolve()
            allowed_root = (root / PurePosixPath(old_relative).parts[0]).resolve()
            if allowed_root not in source.parents:
                raise SystemExit(f"Unsafe asset path: {old_relative}")

            if not source.is_file():
                if new_relative in remote_file_set:
                    print(f"Keeping existing remote asset without re-upload: {new_relative}")
                    retained_remote_assets += 1
                    continue
                if old_relative in remote_file_set:
                    raise SystemExit(
                        f"Local asset is absent and its sharded target is not yet present: "
                        f"{old_relative} -> {new_relative}"
                    )
                raise SystemExit(
                    f"Referenced asset missing locally and remotely: {old_relative}"
                )

            destination = stage / new_relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)
            staged_assets += 1
            if old_relative != new_relative and old_relative in remote_file_set:
                migrated_assets += 1

        (stage / "README.md").write_text(DATASET_CARD, encoding="utf-8")

        # Uploading is additive: no delete_patterns/delete_files call is made.
        # Historical flat paths remain untouched; new uploads use sibling top-level
        # roots so even an already-full legacy directory is never modified.
        result = retry("Upload sharded dataset snapshot", lambda: api.upload_folder(
            repo_id=args.repo_id, repo_type="dataset", folder_path=str(stage),
            path_in_repo="", commit_message=args.commit_message,
            ignore_patterns=[".git/**", ".cache/**"],
        ))

        print(f"Published {staged_assets} referenced assets into sharded paths.")
        print(f"Migrated {migrated_assets} previously remote assets; downloaded {retained_remote_assets}.")
        print("Non-destructive mode: no existing Hugging Face files were deleted.")
        print(f"Geography catalogue: {'published' if geography_data is not None else 'unchanged/not present'}")
        print(f"Repository: https://huggingface.co/datasets/{args.repo_id}")
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
