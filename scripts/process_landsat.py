"""Download and quality-screen Landsat Collection 2 Level-2 scenes over Darvaza.

This first processing stage publishes exploratory optical indices only. It does not
claim crater-boundary segmentation, crater temperature, or validated surface change.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.warp import transform_geom
from shapely.geometry import box, mapping
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config/darvaza-aoi.json").read_text())
OUT = Path(os.getenv("PROCESSING_OUTPUT", "build/processing"))
DAYS_BACK = int(os.getenv("DAYS_BACK", "2920"))
MAX_SCENES = int(os.getenv("MAX_SCENES", "12"))
CLOUD_MAX = float(os.getenv("CLOUD_MAX", "35"))
BBOX = CFG["bbox_wgs84"]
AOI = mapping(box(*BBOX))


def read_clip(asset, geom_wgs84):
    with rasterio.open(asset.href) as src:
        geom = transform_geom("EPSG:4326", src.crs, geom_wgs84)
        arr, transform = mask(src, [geom], crop=True, filled=False)
        return arr[0], transform, src.crs, src.nodata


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
        max_items=500,
    )
    items = list(search.items())
    items.sort(key=lambda x: (x.properties.get("eo:cloud_cover", 100), x.datetime or end))
    # Prefer a spread of acquisition dates rather than processing near-duplicates.
    chosen, seen_months = [], set()
    for item in sorted(items, key=lambda x: x.datetime or end, reverse=True):
        month = (item.datetime.year, item.datetime.month) if item.datetime else None
        if month and month not in seen_months:
            chosen.append(item)
            seen_months.add(month)
        if len(chosen) >= MAX_SCENES:
            break

    results, failures = [], []
    for original in chosen:
        scene_id = original.id
        try:
            item = planetary_computer.sign(original)
            required = ("green", "swir16", "qa_pixel")
            if any(k not in item.assets for k in required):
                raise ValueError("Required Landsat assets missing")
            green, transform, crs, _ = read_clip(item.assets["green"], AOI)
            swir, _, _, _ = read_clip(item.assets["swir16"], AOI)
            qa, _, _, _ = read_clip(item.assets["qa_pixel"], AOI)

            # Landsat C2 QA_PIXEL: fill, dilated cloud, cirrus, cloud, cloud shadow, snow.
            qa_u = np.asarray(qa.filled(0), dtype=np.uint16)
            bad = np.zeros(qa_u.shape, dtype=bool)
            for bit in (0, 1, 2, 3, 4, 5):
                bad |= (qa_u & (1 << bit)) != 0

            # Collection 2 Level-2 optical scale/offset.
            g = np.asarray(green.filled(np.nan), dtype=np.float32) * 0.0000275 - 0.2
            s = np.asarray(swir.filled(np.nan), dtype=np.float32) * 0.0000275 - 0.2
            valid = (~bad) & np.isfinite(g) & np.isfinite(s) & ((g + s) != 0)
            mndwi = np.full(g.shape, np.nan, dtype=np.float32)
            mndwi[valid] = (g[valid] - s[valid]) / (g[valid] + s[valid])
            valid_pct = float(valid.mean() * 100)
            if valid_pct < 20:
                raise ValueError(f"Only {valid_pct:.1f}% valid pixels after QA screening")

            date = original.datetime.date().isoformat()
            stem = f"{date}_{scene_id}".replace("/", "_")
            tif_path = OUT / f"{stem}_mndwi.tif"
            profile = {
                "driver": "GTiff", "height": mndwi.shape[0], "width": mndwi.shape[1],
                "count": 1, "dtype": "float32", "crs": crs, "transform": transform,
                "nodata": -9999.0, "compress": "deflate", "tiled": True,
            }
            with rasterio.open(tif_path, "w", **profile) as dst:
                dst.write(np.where(np.isfinite(mndwi), mndwi, -9999).astype("float32"), 1)

            preview = OUT / f"{stem}_preview.png"
            fig, ax = plt.subplots(figsize=(7, 6), dpi=150)
            im = ax.imshow(mndwi, vmin=-1, vmax=1, cmap="BrBG")
            ax.set_title(f"Darvaza AOI · MNDWI · {date}")
            ax.set_axis_off()
            fig.colorbar(im, ax=ax, fraction=0.046, label="MNDWI")
            fig.tight_layout()
            fig.savefig(preview, bbox_inches="tight")
            plt.close(fig)

            results.append({
                "scene_id": scene_id, "acquired_at": original.datetime.isoformat(),
                "cloud_cover_pct": original.properties.get("eo:cloud_cover"),
                "valid_pixel_pct": round(valid_pct, 2),
                "mndwi_cog": tif_path.name, "preview": preview.name,
                "method": "Landsat C2 L2 green/SWIR1 MNDWI; QA_PIXEL bits 0-5 masked",
                "status": "exploratory_optical_index",
            })
            print(f"PROCESSED {scene_id}: {valid_pct:.1f}% valid")
        except Exception as exc:
            failures.append({"scene_id": scene_id, "error": f"{type(exc).__name__}: {str(exc)[:240]}"})
            print(f"SKIPPED {scene_id}: {type(exc).__name__}: {str(exc)[:160]}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "aoi": CFG, "stage": "landsat_optical_screening",
        "scientific_status": "exploratory_not_independently_validated",
        "processed_count": len(results), "failed_count": len(failures),
        "results": results, "failures": failures,
        "limitations": [
            "MNDWI is a spectral index, not a crater-footprint measurement.",
            "No thermal crater temperature is inferred.",
            "No surface-change claim is made from this single-scene processing stage.",
            "Cloud and shadow screening uses Landsat QA_PIXEL flags; visual review remains required.",
        ],
    }
    (OUT / "processing-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"REPORT: {len(results)} processed, {len(failures)} failed")


if __name__ == "__main__":
    main()
