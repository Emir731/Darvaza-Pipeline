"""Download and process real AOI raster windows from discovered STAC assets.

Only products with successfully read source pixels are emitted. This first production
adapter supports Landsat C2 L2, Sentinel-2 L2A and Sentinel-1 RTC COG assets.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from rasterio.shutil import copy as raster_copy
from rasterio.windows import from_bounds
from pyproj import Transformer
from shapely.geometry import box, mapping
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
AOI = json.loads((ROOT / "config/darvaza-aoi.json").read_text())
OUT = Path(os.getenv("PROCESS_OUTPUT", "build"))
BBOX = AOI["bbox_wgs84"]
TARGET_CRS = "EPSG:32640"
VERSION = "raster-products/1.0"
MAX_SCENES = int(os.getenv("PROCESS_MAX_SCENES", "12"))
MIN_VALID = float(os.getenv("MIN_VALID_PIXEL_PCT", "15"))


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def asset_map(obs):
    return {str(a.get("band")).lower(): a.get("href") for a in obs.get("assets", [])
            if a.get("band") and a.get("href")}


def read_band(href, bounds, resolution, resampling=Resampling.bilinear, masked=True):
    # Retry transient object-store/CDN failures up to five times per asset.
    last_error = None
    for attempt in range(5):
        try:
            with rasterio.Env(AWS_NO_SIGN_REQUEST="YES"):
                with rasterio.open(href) as src:
                    tw = Transformer.from_crs("EPSG:4326", TARGET_CRS, always_xy=True)
                    x0, y0 = tw.transform(bounds[0], bounds[1])
                    x1, y1 = tw.transform(bounds[2], bounds[3])
                    left, right = min(x0, x1), max(x0, x1)
                    bottom, top = min(y0, y1), max(y0, y1)
                    width = max(1, int(np.ceil((right-left)/resolution)))
                    height = max(1, int(np.ceil((top-bottom)/resolution)))
                    transform = from_origin(left, top, resolution, resolution)
                    with WarpedVRT(src, crs=TARGET_CRS, transform=transform,
                                   width=width, height=height, resampling=resampling) as vrt:
                        data = vrt.read(1, masked=masked)
                        # Cast the masked array before filling; integer nodata arrays
                        # cannot accept NaN as a fill value.
                        data = np.ma.asarray(data).astype("float32")
                        return data.filled(np.nan), transform, vrt.nodata
        except Exception as exc:
            last_error = exc
            if attempt == 4:
                break
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Raster read failed after 5 attempts: {last_error}") from last_error


def save_raster(path, array, transform, resolution, tags=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    valid = np.isfinite(array)
    if not valid.any():
        raise ValueError("No valid pixels in output")
    profile = {"driver":"GTiff","height":array.shape[0],"width":array.shape[1],
               "count":1,"dtype":"float32","crs":TARGET_CRS,"transform":transform,
               "nodata":-9999.0,"compress":"deflate","predictor":3,"tiled":True}
    temporary = path.with_name(path.stem + ".source.tif")
    with rasterio.open(temporary,"w",**profile) as dst:
        dst.write(np.where(valid,array,-9999).astype("float32"),1)
        dst.update_tags(**(tags or {}))
    try:
        raster_copy(temporary, path, driver="COG", compress="DEFLATE",
                    blocksize=256, overview_resampling="AVERAGE")
    finally:
        temporary.unlink(missing_ok=True)


def save_preview(path, array, title, cmap="viridis", vmin=None, vmax=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(7,6), dpi=150)
    image = ax.imshow(np.ma.masked_invalid(array), cmap=cmap, vmin=vmin, vmax=vmax)
    ax.set_title(title)
    ax.set_axis_off()
    fig.colorbar(image, ax=ax, shrink=.72)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def landsat_clear_mask(qa):
    qa = np.asarray(qa, dtype="float32")
    qa_bits = np.nan_to_num(qa, nan=1).astype("uint16")
    return np.isfinite(qa) & ((qa_bits & 63) == 0)


def sentinel2_clear_mask(scl):
    scl = np.asarray(scl, dtype="float32")
    classes = np.nan_to_num(scl, nan=0).astype("uint8")
    return np.isfinite(scl) & ~np.isin(classes, [0, 1, 3, 8, 9, 10, 11])


def calculate_mndwi(green, swir):
    green = np.asarray(green, dtype="float32")
    swir = np.asarray(swir, dtype="float32")
    denominator = green + swir
    result = np.full(np.broadcast_shapes(green.shape, swir.shape), np.nan, dtype="float32")
    valid = np.isfinite(green) & np.isfinite(swir) & np.isfinite(denominator) & (np.abs(denominator) > 1e-6)
    np.divide(green - swir, denominator, out=result, where=valid)
    return result


def calculate_vv_db(vv):
    vv = np.asarray(vv, dtype="float32")
    valid = np.isfinite(vv) & (vv > 0) & (vv != -32768)
    result = np.full(vv.shape, np.nan, dtype="float32")
    result[valid] = 10 * np.log10(vv[valid])
    return result


def process_observation(obs):
    source = obs["source_id"]
    bands = asset_map(obs)
    if source == "landsat-c2-l2":
        required = ("red","green","nir08","swir16","qa_pixel")
        resolution = 30
    elif source == "sentinel-2-l2a":
        required = ("b04","b03","b08","b11","scl")
        resolution = 10
    elif source == "sentinel-1-rtc":
        required = ("vv",)
        resolution = 10
    else:
        return None
    if any(k not in bands for k in required):
        return None
    arrays = {}
    transform = None
    for key in required:
        arr, transform, _ = read_band(
            bands[key], BBOX, resolution,
            Resampling.nearest if key in ("qa_pixel", "SCL") else Resampling.bilinear,
            masked=(key != "qa_pixel"),
        )
        arrays[key] = arr
    valid = np.ones_like(arrays[required[0]], dtype=bool)
    if source == "landsat-c2-l2":
        # QA_PIXEL: fill, dilated cloud, cirrus, cloud, cloud shadow, snow.
        valid &= landsat_clear_mask(arrays["qa_pixel"])
        red = arrays["red"] * 0.0000275 - 0.2
        green = arrays["green"] * 0.0000275 - 0.2
        nir = arrays["nir08"] * 0.0000275 - 0.2
        swir = arrays["swir16"] * 0.0000275 - 0.2
        index = calculate_mndwi(green, swir)
        product_name, units, cmap, limits = "MNDWI", "unitless", "BrBG", (-1,1)
        valid &= np.isfinite(index)
    elif source == "sentinel-2-l2a":
        valid &= sentinel2_clear_mask(arrays["scl"])
        red, green, nir, swir = (arrays[k] for k in ("b04","b03","b08","b11"))
        index = calculate_mndwi(green, swir)
        product_name, units, cmap, limits = "MNDWI", "unitless", "BrBG", (-1,1)
        valid &= np.isfinite(index)
    else:
        vv = arrays["vv"]
        index = calculate_vv_db(vv)
        valid &= np.isfinite(index)
        product_name, units, cmap, limits = "VV_BACKSCATTER", "dB", "gray", (-25,5)
    result = np.where(valid, index, np.nan).astype("float32")
    valid_pct = float(valid.mean()*100)
    if valid_pct < MIN_VALID:
        if source == "landsat-c2-l2":
            qa_values = arrays["qa_pixel"]
            qa_pct = float(landsat_clear_mask(qa_values).mean() * 100)
            qa_finite_pct = float(np.isfinite(qa_values).mean() * 100)
            qa_sample = np.unique(qa_values[np.isfinite(qa_values)].astype("uint16"))[:8]
            index_pct = float(np.isfinite(calculate_mndwi(
                arrays["green"] * 0.0000275 - 0.2,
                arrays["swir16"] * 0.0000275 - 0.2)).mean() * 100)
            print(f"DIAGNOSTIC {obs['scene_id']}: QA-finite={qa_finite_pct:.2f}%, QA-clear={qa_pct:.2f}%, QA-sample={qa_sample.tolist()}, MNDWI-finite={index_pct:.2f}%, final-valid={valid_pct:.2f}%")
        raise ValueError(f"Valid AOI pixels {valid_pct:.1f}% below threshold {MIN_VALID:.1f}%")
    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in obs["scene_id"])
    rel = Path("assets") / "products" / source / slug
    tif = OUT / rel.with_suffix(".tif")
    png = OUT / rel.with_suffix(".png")
    save_raster(tif, result, transform, resolution,
                {"source_id":source,"scene_id":obs["scene_id"],"index":product_name,
                 "units":units,"processing_version":VERSION,"valid_pixel_pct":f"{valid_pct:.3f}"})
    save_preview(png, result, f"{source} · {product_name} · {obs['acquired_at']}", cmap, *limits)
    return {"observation_id":obs["id"],"source_id":source,"scene_id":obs["scene_id"],
            "acquired_at":obs["acquired_at"],"processed_at":utc_now(),
            "processing_version":VERSION,"product":product_name,"units":units,
            "valid_pixel_pct":round(valid_pct,3),"resolution_m":resolution,
            "assets":[
                {"id":slug+"-raster","role":"cog","href":rel.with_suffix(".tif").as_posix(),
                 "media_type":"image/tiff; application=geotiff; profile=cloud-optimized","title":product_name+" raster"},
                {"id":slug+"-preview","role":"preview","href":rel.with_suffix(".png").as_posix(),
                 "media_type":"image/png","title":product_name+" preview"}
            ]}


def main():
    manifest_path = Path(os.getenv("MANIFEST_INPUT","build/manifest.json"))
    data = json.loads(manifest_path.read_text())
    candidates = [x for x in data["observations"] if x.get("source_id") in
                  ("landsat-c2-l2","sentinel-2-l2a","sentinel-1-rtc")]
    candidates.sort(key=lambda x: x["acquired_at"], reverse=True)
    processed, errors = [], []
    seen = set()
    for obs in candidates:
        key = (obs["source_id"], obs["scene_id"])
        if key in seen: continue
        seen.add(key)
        if not asset_map(obs): continue
        try:
            result = process_observation(obs)
            if result: processed.append(result)
        except Exception as exc:
            errors.append({"scene_id":obs["scene_id"],"source_id":obs["source_id"],
                           "error":f"{type(exc).__name__}: {str(exc)[:220]}"})
            print(f"PROCESS-FAIL {obs['source_id']} {obs['scene_id']}: {type(exc).__name__}: {exc}")
        if len(processed) >= MAX_SCENES: break
    products_dir = OUT / "products"
    products_dir.mkdir(parents=True, exist_ok=True)
    (products_dir/"index.json").write_text(json.dumps(
        {"generated_at":utc_now(),"processing_version":VERSION,
         "processed_count":len(processed),"products":processed,"errors":errors},
        indent=2)+"\n")
    # Update only observations for which real raster output exists.
    by_id = {x["observation_id"]:x for x in processed}
    for obs in data["observations"]:
        result = by_id.get(obs["id"])
        if result:
            obs["processed_at"] = result["processed_at"]
            obs["processing_version"] = VERSION
            obs["valid_pixel_pct"] = result["valid_pixel_pct"]
            obs["quality_flags"] = [f for f in obs.get("quality_flags",[]) if f.get("code")!="DISCOVERY_ONLY"]
            obs["quality_flags"].append({"code":"PROCESSED_RASTER","severity":"info",
                "message":f"AOI raster processed; {result['valid_pixel_pct']}% valid pixels."})
            obs["assets"].extend(result["assets"])
    data["change_products"] = []
    data["before_after_pairs"] = []
    # A change product is emitted only after two processed rasters share sensor/product/grid.
    grouped = {}
    for p in processed:
        grouped.setdefault((p["source_id"],p["product"]),[]).append(p)
    for (source_id, product), items in grouped.items():
        items.sort(key=lambda x:x["acquired_at"])
        if len(items) < 2: continue
        # Read only our own local rasters; refuse comparison if grids differ.
        first, last = items[-2], items[-1]
        p1 = OUT / next(a["href"] for a in first["assets"] if a["role"]=="cog")
        p2 = OUT / next(a["href"] for a in last["assets"] if a["role"]=="cog")
        with rasterio.open(p1) as a, rasterio.open(p2) as b:
            if a.shape != b.shape or a.transform != b.transform or a.crs != b.crs: continue
            x, y = a.read(1), b.read(1)
            mask = (x != -9999) & (y != -9999)
            if mask.mean()*100 < MIN_VALID: continue
            delta = np.where(mask,y-x,np.nan).astype("float32")
            slug = source_id+"-"+product.lower()+"-change"
            rel = Path("assets")/"products"/"change"/(slug+".tif")
            save_raster(OUT/rel,delta,a.transform,first["resolution_m"],
                        {"method":"last minus previous","input_scenes":first["scene_id"]+","+last["scene_id"]})
            pngrel = rel.with_suffix(".png")
            save_preview(OUT/pngrel,delta,f"{source_id} · {product} change", "RdBu_r")
            product_entry = {"id":slug,"source_id":source_id,"product":product,
                "method":"last minus previous","from_scene":first["scene_id"],"to_scene":last["scene_id"],
                "from_date":first["acquired_at"],"to_date":last["acquired_at"],
                "valid_pixel_pct":round(float(mask.mean()*100),3),
                "assets":[{"id":slug+"-raster","role":"change","href":rel.as_posix(),
                           "media_type":"image/tiff","title":"Difference raster"},
                          {"id":slug+"-preview","role":"preview","href":pngrel.as_posix(),
                           "media_type":"image/png","title":"Difference preview"}],
                "caveat":"Pixel-value difference only; not a validated physical-change or crater-temperature estimate."}
            data["change_products"].append(product_entry)
            data["before_after_pairs"].append({"id":slug,"source_id":source_id,
                "before_scene_id":first["scene_id"],"after_scene_id":last["scene_id"],
                "method":"same-sensor pixel-aligned index/backscatter difference"})
    data["generated_at"] = utc_now()
    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for source_id in sorted({x["source_id"] for x in candidates}):
        source_candidates = [x for x in candidates if x["source_id"] == source_id]
        source_processed = [x for x in processed if x["source_id"] == source_id]
        source_errors = [x for x in errors if x["source_id"] == source_id]
        run_status = "success" if not source_errors else ("partial" if source_processed else "failed")
        data["pipeline_runs"].append({
            "id": f"raster-{source_id}-{run_stamp}", "source_id": source_id,
            "started_at": utc_now(), "finished_at": utc_now(), "status": run_status,
            "stage_reached": "raster_processing", "scenes_discovered": len(source_candidates),
            "scenes_published": len(source_processed), "processing_version": VERSION,
            "errors": source_errors,
        })
    manifest_path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n")
    print(f"Raster processing complete: {len(processed)} scenes, {len(data['change_products'])} change products, {len(errors)} errors.")
    return 0 if processed else 2


if __name__ == "__main__":
    sys.exit(main())
