#!/usr/bin/env python3
"""Download, align, quality-check and compare independent national DEM backups.

This pipeline deliberately publishes separate source rasters and a comparison
report. It never mosaics different DEM products into an unlabeled replacement.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from rasterio.features import geometry_mask
from rasterio.shutil import copy as rio_copy
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1"
WIDTH, HEIGHT = 720, 540
SOURCES = {
    "cop-dem-glo-30": {
        "collection": "cop-dem-glo-30",
        "name": "Copernicus DEM GLO-30",
        "asset_candidates": ["data", "elevation"],
        "vertical_reference": "EGM2008 (verify product metadata per item)",
        "surface_semantics": "Digital surface model; buildings and vegetation may affect elevations",
    },
    "nasadem": {
        "collection": "nasadem",
        "name": "NASADEM",
        "asset_candidates": ["data", "elevation"],
        "vertical_reference": "EGM96 (verify product metadata per item)",
        "surface_semantics": "SRTM-derived elevation surface; not assumed identical to Copernicus DSM",
    },
    "alos-dem": {
        "collection": "alos-dem",
        "name": "ALOS World 3D",
        "asset_candidates": ["data", "dem", "elevation"],
        "vertical_reference": "Product metadata required; do not assume datum equivalence",
        "surface_semantics": "DSM; surface objects may affect elevation",
    },
}

def load_boundary(path: Path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    features = payload.get("features") or ([payload] if payload.get("type") == "Feature" else [])
    geometries = [shape(f["geometry"]) for f in features if f.get("geometry")]
    if not geometries:
        raise ValueError("No polygon geometry found in Turkmenistan ADM0 boundary")
    return unary_union(geometries)

def choose_asset(item):
    for key in SOURCES[item.collection_id]["asset_candidates"]:
        if key in item.assets:
            return key, item.assets[key]
    candidates = [(key, asset) for key, asset in item.assets.items()
                  if asset.media_type and ("geotiff" in asset.media_type.lower() or "tiff" in asset.media_type.lower())]
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError(f"{item.id}: cannot identify an unambiguous elevation GeoTIFF asset")

def make_grid(boundary):
    west, south, east, north = boundary.bounds
    transform = from_origin(west, north, (east-west)/WIDTH, (north-south)/HEIGHT)
    inside = geometry_mask([mapping(boundary)], out_shape=(HEIGHT, WIDTH),
                           transform=transform, invert=True)
    return transform, inside, (west, south, east, north)

def download_and_grid(collection_id, boundary, grid, out_path):
    transform, inside, bounds = grid
    catalog = Client.open(CATALOG, modifier=planetary_computer.sign_inplace)
    search = catalog.search(collections=[collection_id], intersects=mapping(boundary), max_items=120)
    items = list(search.items())
    if not items:
        return {"status": "unavailable", "reason": "STAC search returned no intersecting items",
                "collection": collection_id, "item_count": 0}
    destination = np.full((HEIGHT, WIDTH), np.nan, dtype=np.float32)
    used, errors = [], []
    for item in sorted(items, key=lambda x: (x.datetime or datetime.min.replace(tzinfo=timezone.utc))):
        try:
            key, asset = choose_asset(item)
            with rasterio.open(asset.href) as src:
                # Capture all metadata while the remote GDAL dataset is open.
                # Reprojection may invalidate a remote band handle on some GDAL builds.
                src_transform = src.transform
                src_crs = src.crs
                src_nodata = src.nodata
                raster_metadata = {
                    "raster_crs": src_crs.to_string() if src_crs else None,
                    "raster_nodata": src_nodata,
                    "raster_dtype": src.dtypes[0] if src.dtypes else None,
                    "raster_units": src.units[0] if src.units else None,
                    "raster_band_tags": src.tags(1),
                    "raster_dataset_tags": src.tags(),
                }
                tile = np.full((HEIGHT, WIDTH), np.nan, dtype=np.float32)
                reproject(
                    source=rasterio.band(src, 1),
                    destination=tile,
                    src_transform=src_transform,
                    src_crs=src_crs,
                    src_nodata=src_nodata,
                    dst_transform=transform,
                    dst_crs="EPSG:4326",
                    dst_nodata=np.nan,
                    resampling=Resampling.bilinear,
                    num_threads=2,
                )
            valid = np.isfinite(tile) & inside & ~np.isfinite(destination)
            added = int(valid.sum())
            if added == 0:
                raise ValueError("Raster tile added no valid pixels inside the national grid")
            destination[valid] = tile[valid]
            used.append({
                "item_id": item.id,
                "datetime": item.datetime.isoformat() if item.datetime else None,
                "asset": key,
                "asset_href": asset.href.split("?")[0],
                "collection": collection_id,
                "valid_pixels_added": added,
                "item_projection_epsg": item.properties.get("proj:epsg"),
                "item_projection_shape": item.properties.get("proj:shape"),
                "item_projection_transform": item.properties.get("proj:transform"),
                **raster_metadata,
            })
        except Exception as exc:
            errors.append({"item_id": item.id, "error": f"{type(exc).__name__}: {exc}"})
    destination[~inside] = np.nan
    valid_count = int(np.isfinite(destination).sum())
    country_count = int(inside.sum())
    coverage = valid_count / country_count if country_count else 0.0
    if valid_count:
        profile = {
            "driver": "GTiff", "height": HEIGHT, "width": WIDTH, "count": 1,
            "dtype": "float32", "crs": "EPSG:4326", "transform": transform,
            "nodata": np.nan, "compress": "deflate", "predictor": 3, "tiled": True,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = out_path.with_name(out_path.stem + "_raw.tif")
        try:
            with rasterio.open(raw_path, "w", **profile) as dst:
                dst.write(destination, 1)
                dst.update_tags(source_collection=collection_id, processing_grid="national_720x540_EPSG4326")
            rio_copy(raw_path, out_path, driver="COG", compress="DEFLATE",
                     blocksize=256, overview_resampling="AVERAGE")
        finally:
            raw_path.unlink(missing_ok=True)
        with rasterio.open(out_path) as check:
            if check.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") != "COG":
                raise RuntimeError(f"Output is not a Cloud Optimized GeoTIFF: {out_path}")
    return {
        "status": "downloaded_and_processed" if coverage >= 0.5 and used else "no_source_items_processed" if not used else "partial_coverage",
        "collection": collection_id, "item_count": len(items), "used_items": used,
        "failed_items": errors, "valid_pixels": valid_count, "country_pixels": country_count,
        "coverage_fraction": round(coverage, 6), "output": str(out_path) if valid_count else None,
        "array": destination,
    }

def compare(primary, backup):
    overlap = np.isfinite(primary) & np.isfinite(backup)
    n = int(overlap.sum())
    if n < 100:
        return {"status": "insufficient_overlap", "overlap_pixels": n}
    delta = backup[overlap].astype(np.float64) - primary[overlap].astype(np.float64)
    abs_delta = np.abs(delta)
    return {
        "status": "comparison_only_vertical_datum_and_surface_semantics_must_be_reviewed",
        "overlap_pixels": n,
        "bias_backup_minus_primary_m": round(float(np.mean(delta)), 3),
        "mae_m": round(float(np.mean(abs_delta)), 3),
        "rmse_m": round(float(np.sqrt(np.mean(delta**2))), 3),
        "absolute_difference_p50_m": round(float(np.percentile(abs_delta, 50)), 3),
        "absolute_difference_p90_m": round(float(np.percentile(abs_delta, 90)), 3),
        "absolute_difference_p95_m": round(float(np.percentile(abs_delta, 95)), 3),
        "correlation": round(float(np.corrcoef(primary[overlap], backup[overlap])[0, 1]), 5)
            if np.std(primary[overlap]) > 0 and np.std(backup[overlap]) > 0 else None,
    }

def determine_overall_status(backups):
    """Report processing readiness without implying scientific validation."""
    eligible = [
        item for item in backups
        if item.get("status") == "downloaded_and_processed"
        and bool(item.get("used_items"))
        and item.get("coverage_fraction", 0) >= 0.90
        and item.get("valid_pixels", 0) >= 10000
    ]
    return (
        "processed_backups_available_review_pending" if eligible
        else "no_backup_passed_download_and_coverage_gate"
    )


def main():
    root = Path(os.environ.get("DATA_REPO", "data-source"))
    boundary_path = root / "geography/assets/turkmenistan-adm0.geojson"
    if not boundary_path.exists():
        boundary_path = root / "geography/turkmenistan-boundary.geojson"
    boundary = load_boundary(boundary_path)
    grid = make_grid(boundary)
    output = Path(os.environ.get("OUTPUT_DIR", "build/multisource-backups/elevation-3d"))
    report = {
        "schema_version": "1.0.0",
        "module_id": "elevation-3d",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "primary": {
            "id": "COPERNICUS_DEM_GLO30",
            "name": "Copernicus DEM GLO-30",
            "note": "Primary Copernicus DEM is downloaded again from STAC and sampled on the identical grid as the independent backups.",
        },
        "grid": {"width": WIDTH, "height": HEIGHT, "crs": "EPSG:4326",
                 "bounds_wsen": list(grid[2]), "inside_pixels": int(grid[1].sum())},
        "comparison_policy": "No automatic substitution or fusion. Compare only common valid pixels; vertical datum and DSM/DTM semantics remain explicit.",
        "backups": [],
    }
    arrays = {}
    primary_result = download_and_grid("cop-dem-glo-30", boundary, grid, output / "cop-dem-glo-30-primary.tif")
    primary_array = primary_result.pop("array", None)
    if primary_array is not None:
        arrays["cop-dem-glo-30"] = primary_array
    report["primary"].update(primary_result)
    report["primary"]["quality_checks"] = {
        "downloaded_items": bool(report["primary"].get("used_items")),
        "country_coverage_at_least_90pct": bool(report["primary"].get("coverage_fraction", 0) >= 0.90),
        "at_least_10000_valid_pixels": bool(report["primary"].get("valid_pixels", 0) >= 10000),
    }
    for source_id, spec in SOURCES.items():
        if source_id == "cop-dem-glo-30":
            continue
        result = download_and_grid(spec["collection"], boundary, grid, output / f"{source_id}.tif")
        arr = result.pop("array", None)
        if arr is not None:
            arrays[source_id] = arr
        result.update({
            "source_id": source_id, "name": spec["name"],
            "vertical_reference": spec["vertical_reference"],
            "surface_semantics": spec["surface_semantics"],
            "quality_checks": {
                "country_coverage_at_least_90pct": bool(result.get("coverage_fraction", 0) >= 0.90),
                "at_least_10000_valid_pixels": bool(result.get("valid_pixels", 0) >= 10000),
                "downloaded_items": bool(result.get("used_items")),
            },
        })
        report["backups"].append(result)
    # Compare every backup with the independently downloaded primary on the same grid.
    primary = arrays.get("cop-dem-glo-30")
    for row in report["backups"]:
        source_id = row["source_id"]
        row["comparison"] = (
            compare(primary, arrays[source_id])
            if primary is not None and source_id in arrays
            else {"status": "not_comparable", "reason": "primary or backup raster unavailable"}
        )
    # Download/coverage success is not scientific validation.
    report["overall_status"] = determine_overall_status(report["backups"])
    report["scientific_validation"] = {
        "status": "pending_vertical_datum_and_surface_semantics_review",
        "comparison_metrics_are_final_accuracy_claims": False,
        "automatic_substitution": False,
        "automatic_fusion": False,
        "required_before_accuracy_ranking": [
            "Confirm item-level vertical reference for every source",
            "Transform all sources to one documented vertical datum",
            "Resolve DSM versus DTM surface-definition differences",
            "Review residuals on common valid pixels against independent checkpoints",
        ],
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "backups"}, ensure_ascii=False))
    for row in report["backups"]:
        print(f"{row['source_id']}: {row['status']} coverage={row.get('coverage_fraction', 0):.1%} items={len(row.get('used_items', []))}")
    # A missing source or incomplete national coverage must fail visibly, not pass as a successful backup.
    primary_ok = (
        report["primary"].get("status") == "downloaded_and_processed"
        and report["primary"]["quality_checks"]["downloaded_items"]
        and report["primary"]["quality_checks"]["country_coverage_at_least_90pct"]
        and report["primary"]["quality_checks"]["at_least_10000_valid_pixels"]
    )
    if not primary_ok:
        raise SystemExit("Primary Copernicus DEM did not pass source-download and national coverage QA")
    if not any(
        x.get("status") == "downloaded_and_processed"
        and x["quality_checks"]["downloaded_items"]
        and x["quality_checks"]["country_coverage_at_least_90pct"]
        and x["quality_checks"]["at_least_10000_valid_pixels"]
        for x in report["backups"]
    ):
        raise SystemExit("No elevation backup passed source-download and national coverage QA")

if __name__ == "__main__":
    main()
