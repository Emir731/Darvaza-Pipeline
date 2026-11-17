"""Create exploratory Landsat MNDWI rasters for the Darvaza AOI.

Outputs are clipped GeoTIFFs and previews. This is not crater segmentation,
temperature retrieval, or a validated surface-change product.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.shutil import copy as rio_copy
from rasterio.warp import transform_geom
from shapely.geometry import box, mapping

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config/darvaza-aoi.json").read_text(encoding="utf-8"))
OUT = Path(os.getenv("PROCESSING_OUTPUT", "build/processing"))
DAYS_BACK = max(30, min(int(os.getenv("DAYS_BACK", "2920")), 3650))
MAX_SCENES = max(1, min(int(os.getenv("MAX_SCENES", "12")), 30))
CLOUD_MAX = max(0.0, min(float(os.getenv("CLOUD_MAX", "35")), 100.0))
BBOX = CFG["bbox_wgs84"]
AOI = mapping(box(*BBOX))
QA_BAD_BITS = (0, 1, 2, 3, 4, 5)


def compute_mndwi(green_dn, swir_dn, qa_pixel):
    """Return (MNDWI float32 array, valid bool mask) using C2 L2 SR scaling."""
    green_ma = np.ma.asarray(green_dn)
    swir_ma = np.ma.asarray(swir_dn)
    qa_ma = np.ma.asarray(qa_pixel)
    if green_ma.shape != swir_ma.shape or green_ma.shape != qa_ma.shape:
        raise ValueError("Green, SWIR1 and QA_PIXEL arrays must have identical shapes")

    g_mask = np.ma.getmaskarray(green_ma)
    s_mask = np.ma.getmaskarray(swir_ma)
    q_mask = np.ma.getmaskarray(qa_ma)
    g = np.asarray(green_ma.data, dtype=np.float32).copy()
    s = np.asarray(swir_ma.data, dtype=np.float32).copy()
    g[g_mask] = np.nan
    s[s_mask] = np.nan
    g = g * 0.0000275 - 0.2
    s = s * 0.0000275 - 0.2
    qa = np.asarray(qa_ma.filled(1), dtype=np.uint16)

    bad_qa = np.zeros(qa.shape, dtype=bool)
    for bit in QA_BAD_BITS:
        bad_qa |= (qa & (1 << bit)) != 0

    denominator = g + s
    valid = (
        ~(g_mask | s_mask | q_mask | bad_qa)
        & np.isfinite(g) & np.isfinite(s)
        & (np.abs(denominator) > 1e-4)
    )
    result = np.full(g.shape, np.nan, dtype=np.float32)
    result[valid] = (g[valid] - s[valid]) / denominator[valid]
    return result, valid


def read_clip(asset, geom_wgs84):
    with rasterio.open(asset.href) as src:
        if src.crs is None:
            raise ValueError(f"Asset has no CRS: {asset.href}")
        geom = transform_geom("EPSG:4326", src.crs, geom_wgs84)
        data, transform = mask(src, [geom], crop=True, filled=False)
        return data[0], transform, src.crs


def select_date_spread(items):
    """Select the newest available scene from each month, bounded by MAX_SCENES."""
    ordered = sorted(
        (item for item in items if item.datetime is not None),
        key=lambda item: item.datetime,
        reverse=True,
    )
    chosen, months = [], set()
    for item in ordered:
        month = (item.datetime.year, item.datetime.month)
        if month in months:
            continue
        chosen.append(item)
        months.add(month)
        if len(chosen) >= MAX_SCENES:
            break
    return chosen


def write_cog(mndwi, valid, transform, crs, output_path: Path, scene_id: str):
    """Write a tiled Cloud Optimized GeoTIFF and verify GDAL reports COG layout."""
    raw_path = output_path.with_name(output_path.stem + "_temporary.tif")
    profile = {
        "driver": "GTiff", "height": mndwi.shape[0], "width": mndwi.shape[1],
        "count": 1, "dtype": "float32", "crs": crs, "transform": transform,
        "nodata": -9999.0, "compress": "deflate", "tiled": True,
    }
    try:
        with rasterio.open(raw_path, "w", **profile) as dst:
            dst.write(np.where(valid, mndwi, -9999.0).astype("float32"), 1)
            dst.update_tags(
                product="MNDWI",
                method="(Green - SWIR1) / (Green + SWIR1)",
                reflectance_scaling="DN * 0.0000275 - 0.2",
                qa_pixel_mask="bits 0-5",
                scientific_status="exploratory_not_independently_validated",
                source_scene_id=scene_id,
            )
        rio_copy(
            raw_path, output_path, driver="COG",
            compress="DEFLATE", blocksize=512,
            overview_resampling="NEAREST",
        )
    finally:
        raw_path.unlink(missing_ok=True)
    with rasterio.open(output_path) as check:
        if check.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") != "COG":
            raise RuntimeError("Output is not recognized as a Cloud Optimized GeoTIFF")
        if check.count != 1 or check.crs is None or check.nodata != -9999.0:
            raise RuntimeError("COG output metadata validation failed")
    return output_path


def process_scene(original):
    item = planetary_computer.sign(original)
    required = ("green", "swir16", "qa_pixel")
    missing = [key for key in required if key not in item.assets]
    if missing:
        raise ValueError(f"Required Landsat assets missing: {', '.join(missing)}")

    green, transform, crs = read_clip(item.assets["green"], AOI)
    swir, swir_transform, swir_crs = read_clip(item.assets["swir16"], AOI)
    qa, qa_transform, qa_crs = read_clip(item.assets["qa_pixel"], AOI)
    if green.shape != swir.shape or green.shape != qa.shape:
        raise ValueError("Clipped band shapes do not match")
    if transform != swir_transform or transform != qa_transform:
        raise ValueError("Clipped band geotransforms do not match")
    if crs != swir_crs or crs != qa_crs:
        raise ValueError("Clipped band coordinate reference systems do not match")

    mndwi, valid = compute_mndwi(green, swir, qa)
    valid_pct = float(valid.mean() * 100.0)
    if not np.isfinite(valid_pct) or valid_pct < 20.0:
        raise ValueError(f"Insufficient valid pixels after QA screening: {valid_pct:.2f}%")

    acquired = original.datetime
    date = acquired.date().isoformat()
    stem = f"{date}_{original.id}".replace("/", "_")
    OUT.mkdir(parents=True, exist_ok=True)
    tif_path = OUT / f"{stem}_mndwi_cog.tif"
    write_cog(mndwi, valid, transform, crs, tif_path, original.id)

    preview = OUT / f"{stem}_preview.png"
    display = np.ma.masked_where(~valid, mndwi)
    fig, ax = plt.subplots(figsize=(7, 6), dpi=150)
    im = ax.imshow(display, vmin=-1, vmax=1, cmap="BrBG")
    ax.set_title(f"Darvaza AOI · MNDWI · {date}")
    ax.set_axis_off()
    fig.colorbar(im, ax=ax, fraction=0.046, label="MNDWI")
    fig.tight_layout()
    fig.savefig(preview, bbox_inches="tight")
    plt.close(fig)

    return {
        "scene_id": original.id,
        "acquired_at": acquired.isoformat(),
        "cloud_cover_pct": original.properties.get("eo:cloud_cover"),
        "valid_pixel_pct": round(valid_pct, 2),
        "cog": tif_path.name,
        "preview": preview.name,
        "method": "Landsat C2 L2 green/SWIR1 MNDWI; QA_PIXEL bits 0-5 masked",
        "status": "exploratory_optical_index",
    }


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=DAYS_BACK)
    client = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
    search = client.search(
        collections=["landsat-c2-l2"],
        bbox=BBOX,
        datetime=f"{start.isoformat()}/{end.isoformat()}",
        query={"eo:cloud_cover": {"lt": CLOUD_MAX}},
        max_items=1000,
    )
    chosen = select_date_spread(list(search.items()))
    if not chosen:
        raise RuntimeError("No Landsat scenes with acquisition timestamps were found for the AOI.")

    results, failures = [], []
    for original in chosen:
        try:
            result = process_scene(original)
            results.append(result)
            print(f"PROCESSED {original.id}: {result['valid_pixel_pct']:.2f}% valid")
        except Exception as exc:
            failures.append({
                "scene_id": original.id,
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            })
            print(f"SKIPPED {original.id}: {type(exc).__name__}: {str(exc)[:160]}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "aoi": CFG,
        "stage": "landsat_optical_screening",
        "scientific_status": "exploratory_not_independently_validated",
        "selected_count": len(chosen),
        "processed_count": len(results),
        "failed_count": len(failures),
        "results": results,
        "failures": failures,
        "limitations": [
            "MNDWI is a spectral index, not a crater-footprint measurement.",
            "No thermal crater temperature is inferred.",
            "No surface-change claim is made by this single-scene stage.",
            "QA_PIXEL screening is not a substitute for visual quality review.",
            "The AOI is an approximate bounding box, not a surveyed crater boundary.",
        ],
    }
    (OUT / "processing-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"REPORT: {len(results)} processed, {len(failures)} failed "
        f"from {len(chosen)} selected"
    )
    if not results:
        raise RuntimeError("No Landsat scene produced a valid raster; refusing a success result.")


if __name__ == "__main__":
    main()
