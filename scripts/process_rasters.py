"""Download and process real AOI raster windows from discovered STAC assets.

Only products with successfully read source pixels are emitted. Products include
Landsat C2 surface reflectance indices and ST_B10 surface temperature, Sentinel-2
indices, and Sentinel-1 RTC backscatter.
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
from shapely.geometry import box, mapping, shape
from shapely.ops import transform as shapely_transform
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
AOI = json.loads((ROOT / "config/darvaza-aoi.json").read_text())
OUT = Path(os.getenv("PROCESS_OUTPUT", "build"))
BBOX = AOI["bbox_wgs84"]
AOI_GEOMETRY = AOI.get("geometry")
TARGET_CRS = "EPSG:32640"
VERSION = "raster-products/1.2"
MAX_SCENES = int(os.getenv("PROCESS_MAX_SCENES", "12"))
MIN_VALID = float(os.getenv("MIN_VALID_PIXEL_PCT", "15"))
MIN_CHANGE_PIXELS = int(os.getenv("MIN_CHANGE_PIXELS", "20"))


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def aoi_pixel_mask(array_shape, transform):
    """Return True only for pixel centers inside the configured crater polygon."""
    if not AOI_GEOMETRY:
        return np.ones(array_shape, dtype=bool)
    projector = Transformer.from_crs("EPSG:4326", TARGET_CRS, always_xy=True)
    projected = shapely_transform(projector.transform, shape(AOI_GEOMETRY))
    return geometry_mask([mapping(projected)], out_shape=array_shape,
                         transform=transform, invert=True, all_touched=False)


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


def landsat_st_uncertainty_mask(qa, max_uncertainty_k=3.0):
    """Keep ST pixels with uncertainty <= project-selected 3 K screen.

    USGS ST_QA is stored in Kelvin with a 0.01 scale factor. The 3 K
    cutoff is a project QC choice, not an official USGS validity threshold.
    """
    qa = np.asarray(qa, dtype="float32")
    uncertainty_k = qa * 0.01
    return np.isfinite(qa) & (qa >= 0) & (uncertainty_k <= max_uncertainty_k)


def calculate_landsat_surface_temperature(dn):
    """Convert Landsat Collection 2 ST_B10 DN to Kelvin; zero is fill."""
    dn = np.asarray(dn, dtype="float32")
    result = np.full(dn.shape, np.nan, dtype="float32")
    # USGS Collection 2 ST_B10 valid DN range starts at 293; lower values are fill/invalid.
    valid = np.isfinite(dn) & (dn >= 293) & (dn <= 65535)
    result[valid] = dn[valid] * 0.00341802 + 149.0
    return result


def calculate_vv_db(vv):
    vv = np.asarray(vv, dtype="float32")
    valid = np.isfinite(vv) & (vv > 0) & (vv != -32768)
    result = np.full(vv.shape, np.nan, dtype="float32")
    result[valid] = 10 * np.log10(vv[valid])
    return result

def calculate_change(before, after, nodata=-9999.0):
    """Return aligned raster difference, common-data mask and descriptive statistics."""
    before = np.asarray(before, dtype="float32")
    after = np.asarray(after, dtype="float32")
    if before.shape != after.shape:
        raise ValueError("Change inputs must have identical array shapes")
    valid = (np.isfinite(before) & np.isfinite(after)
             & (before != nodata) & (after != nodata))
    if not valid.any():
        raise ValueError("Change inputs have no common valid pixels")
    delta = np.where(valid, after - before, np.nan).astype("float32")
    values = delta[valid]
    stats = {
        "valid_pixel_count": int(valid.sum()),
        "mean": round(float(np.mean(values)), 6),
        "median": round(float(np.median(values)), 6),
        "standard_deviation": round(float(np.std(values)), 6),
        "mean_absolute_change": round(float(np.mean(np.abs(values))), 6),
        "p95_absolute_change": round(float(np.percentile(np.abs(values), 95)), 6),
    }
    return delta, valid, stats


def write_product(obs, product_name, units, array, valid, transform, resolution, cmap, limits, tags=None, aoi_mask=None, diagnostic=None):
    """Write one independently quality-screened raster product and preview."""
    result = np.where(valid, array, np.nan).astype("float32")
    denominator = int(np.count_nonzero(aoi_mask)) if aoi_mask is not None else valid.size
    valid_pct = float(np.count_nonzero(valid) / max(denominator, 1) * 100)
    if valid_pct < MIN_VALID:
        detail = f"; {diagnostic}" if diagnostic else ""
        raise ValueError(f"{product_name}: valid AOI pixels {valid_pct:.1f}% below threshold {MIN_VALID:.1f}%{detail}")
    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in obs["scene_id"])
    product_slug = product_name.lower().replace(" ", "_")
    stem = f"{slug}_{product_slug}"
    rel = Path("assets") / "products" / obs["source_id"] / stem
    tif, png = OUT / rel.with_suffix(".tif"), OUT / rel.with_suffix(".png")
    product_tags = {
        "source_id": obs["source_id"], "scene_id": obs["scene_id"],
        "product": product_name, "units": units,
        "processing_version": VERSION, "valid_pixel_pct": f"{valid_pct:.3f}",
    }
    product_tags.update(tags or {})
    save_raster(tif, result, transform, resolution, product_tags)
    save_preview(png, result, f"{obs['source_id']} · {product_name} · {obs['acquired_at']}", cmap, *limits)
    return {
        "observation_id": obs["id"], "source_id": obs["source_id"],
        "scene_id": obs["scene_id"], "acquired_at": obs["acquired_at"],
        "processed_at": utc_now(), "processing_version": VERSION,
        "product": product_name, "units": units,
        "valid_pixel_pct": round(valid_pct, 3), "resolution_m": resolution,
        "comparison_group": obs.get("comparison_group"),
        "quality": {
            "st_qa_status": (tags or {}).get("st_qa_status"),
            "interpretation": (tags or {}).get("interpretation"),
            "uncertainty_screen": (tags or {}).get("project_uncertainty_screen"),
        },
        "assets": [
            {"id": stem + "-raster", "role": "cog", "href": rel.with_suffix(".tif").as_posix(),
             "media_type": "image/tiff; application=geotiff; profile=cloud-optimized",
             "title": product_name + " raster"},
            {"id": stem + "-preview", "role": "preview", "href": rel.with_suffix(".png").as_posix(),
             "media_type": "image/png", "title": product_name + " preview"},
        ],
    }


def process_observation(obs, warnings=None):
    warnings = warnings if warnings is not None else []
    source = obs["source_id"]
    bands = asset_map(obs)
    products = []
    if source == "landsat-c2-l2":
        required = ("red", "green", "nir08", "swir16", "qa_pixel")
        resolution = 30
    elif source == "sentinel-2-l2a":
        required = ("b04", "b03", "b08", "b11", "scl")
        resolution = 20  # MNDWI uses B11, whose native Sentinel-2 resolution is 20 m.
    elif source == "sentinel-1-rtc":
        required = ("vv",)
        resolution = 10
    else:
        return products
    missing = [k for k in required if k not in bands]
    if missing:
        warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                         "product": "SCENE", "reason": "Missing required assets: " + ", ".join(missing)})
        return products

    arrays, transform = {}, None
    for key in required:
        arr, transform, _ = read_band(
            bands[key], BBOX, resolution,
            Resampling.nearest if key in ("qa_pixel", "scl") else Resampling.bilinear,
            masked=(key != "qa_pixel"),
        )
        arrays[key] = arr

    inside_aoi = aoi_pixel_mask(arrays[required[0]].shape, transform)
    if source == "landsat-c2-l2":
        clear = landsat_clear_mask(arrays["qa_pixel"]) & inside_aoi
        green = arrays["green"] * 0.0000275 - 0.2
        swir = arrays["swir16"] * 0.0000275 - 0.2
        mndwi = calculate_mndwi(green, swir)
        mndwi_valid = clear & np.isfinite(mndwi)
        aoi_count = max(int(inside_aoi.sum()), 1)
        source_coverage = 100 * float((np.isfinite(arrays["green"]) & np.isfinite(arrays["swir16"]) & inside_aoi).sum()) / aoi_count
        clear_coverage = 100 * float(clear.sum()) / aoi_count
        mndwi_diagnostic = (
            f"source-data coverage inside boundary={source_coverage:.1f}%; "
            f"clear-pixel coverage after QA mask={clear_coverage:.1f}%. "
            "Low source coverage suggests scene-edge/nodata overlap; good source coverage but low clear coverage suggests cloud/shadow/snow/fill masking."
        )
        try:
            products.append(write_product(
                obs, "MNDWI", "unitless", mndwi, mndwi_valid, transform, resolution,
                "BrBG", (-1, 1),
                {"method": "Landsat Collection 2 surface reflectance; (Green-SWIR1)/(Green+SWIR1)"},
                aoi_mask=inside_aoi, diagnostic=mndwi_diagnostic,
            ))
        except ValueError as exc:
            warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                             "product": "MNDWI", "reason": str(exc)})
            print(f"PRODUCT-SKIP {obs['scene_id']} MNDWI: {exc}")

        # Planetary Computer's lwir11 asset is Landsat Collection 2 ST_B10.
        # USGS scaling: Kelvin = DN * 0.00341802 + 149.0; zero is fill.
        if "lwir11" in bands:
            try:
                # Landsat TIRS has ~100 m native thermal resolution; do not
                # misrepresent the 30 m resampled delivery grid as 30 m thermal detail.
                thermal_resolution = 100
                thermal_dn, thermal_transform, _ = read_band(
                    bands["lwir11"], BBOX, thermal_resolution, Resampling.bilinear, masked=True
                )
                thermal_qa, _, _ = read_band(
                    bands["qa_pixel"], BBOX, thermal_resolution, Resampling.nearest, masked=False
                )
                temperature_k = calculate_landsat_surface_temperature(thermal_dn)
                thermal_inside_aoi = aoi_pixel_mask(temperature_k.shape, thermal_transform)
                st_qa_available = "st_qa" in bands
                if st_qa_available:
                    st_qa, _, _ = read_band(
                        bands["st_qa"], BBOX, thermal_resolution, Resampling.nearest, masked=True
                    )
                    uncertainty_ok = landsat_st_uncertainty_mask(st_qa)
                else:
                    # The Planetary Computer item may not expose the optional
                    # ST_QA band. Keep the LST estimate, but disclose that its
                    # per-pixel uncertainty could not be screened.
                    uncertainty_ok = np.ones(temperature_k.shape, dtype=bool)
                thermal_clear = landsat_clear_mask(thermal_qa) & thermal_inside_aoi
                thermal_valid = thermal_clear & np.isfinite(temperature_k) & uncertainty_ok
                thermal_count = max(int(thermal_inside_aoi.sum()), 1)
                thermal_source_pct = 100 * float((np.isfinite(thermal_dn) & thermal_inside_aoi).sum()) / thermal_count
                thermal_clear_pct = 100 * float(thermal_clear.sum()) / thermal_count
                thermal_uncertainty_pct = (
                    100 * float((uncertainty_ok & thermal_inside_aoi).sum()) / thermal_count
                    if st_qa_available else None
                )
                thermal_diagnostic = (
                    f"thermal source coverage={thermal_source_pct:.1f}%; clear QA coverage={thermal_clear_pct:.1f}%; "
                    + (f"ST_QA <= 3 K coverage={thermal_uncertainty_pct:.1f}%." if st_qa_available
                       else "ST_QA uncertainty band unavailable; uncertainty was not screened.")
                )
                products.append(write_product(
                    obs, "SURFACE_TEMPERATURE", "K", temperature_k, thermal_valid,
                    thermal_transform, thermal_resolution, "inferno", (250, 340),
                    {
                        "native_resolution_m": "100",
                        "input_band": "ST_B10 (Planetary Computer lwir11)",
                        "scale_factor": "0.00341802", "additive_offset_k": "149.0",
                        "method": "USGS Landsat Collection 2 Level-2 surface temperature scaling",
                        "interpretation": "Land surface temperature; not fire temperature or a direct crater-core temperature measurement",
                        "st_qa_status": "screened" if st_qa_available else "not_available_from_catalogue",
                        "st_qa_scale": "0.01 K when supplied",
                        "project_uncertainty_screen": "ST_QA <= 3.0 K when supplied; project QC threshold, not an official USGS threshold",
                    },
                    aoi_mask=thermal_inside_aoi, diagnostic=thermal_diagnostic,
                ))
            except Exception as exc:
                # A missing/invalid ST product must not discard a valid optical index.
                warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                                 "product": "SURFACE_TEMPERATURE",
                                 "reason": f"{type(exc).__name__}: {str(exc)[:180]}"})
                print(f"THERMAL-SKIP {obs['scene_id']}: {type(exc).__name__}: {str(exc)[:180]}")
        else:
            warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                             "product": "SURFACE_TEMPERATURE",
                             "reason": "ST_B10/lwir11 thermal asset unavailable"})

    elif source == "sentinel-2-l2a":
        clear = sentinel2_clear_mask(arrays["scl"]) & inside_aoi
        mndwi = calculate_mndwi(arrays["b03"], arrays["b11"])
        valid = clear & np.isfinite(mndwi)
        aoi_count = max(int(inside_aoi.sum()), 1)
        source_coverage = 100 * float((np.isfinite(arrays["b03"]) & np.isfinite(arrays["b11"]) & inside_aoi).sum()) / aoi_count
        clear_coverage = 100 * float(clear.sum()) / aoi_count
        mndwi_diagnostic = (
            f"source-data coverage inside boundary={source_coverage:.1f}%; "
            f"clear-pixel coverage after SCL mask={clear_coverage:.1f}%. "
            "Low source coverage suggests scene-edge/nodata overlap; low clear coverage suggests cloud, shadow, snow or invalid SCL classes."
        )
        try:
            products.append(write_product(
                obs, "MNDWI", "unitless", mndwi, valid, transform, resolution,
                "BrBG", (-1, 1),
                {"method": "Sentinel-2 L2A; (Green-SWIR1)/(Green+SWIR1); output grid follows 20 m SWIR1 band"},
                aoi_mask=inside_aoi, diagnostic=mndwi_diagnostic,
            ))
        except ValueError as exc:
            warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                             "product": "MNDWI", "reason": str(exc)})
            print(f"PRODUCT-SKIP {obs['scene_id']} MNDWI: {exc}")

    else:
        vv_db = calculate_vv_db(arrays["vv"])
        valid = np.isfinite(vv_db) & inside_aoi
        try:
            products.append(write_product(
                obs, "VV_BACKSCATTER", "dB", vv_db, valid, transform, resolution,
                "gray", (-25, 5),
                {"method": "Sentinel-1 RTC VV linear power converted to dB"},
                aoi_mask=inside_aoi,
            ))
        except ValueError as exc:
            warnings.append({"scene_id": obs["scene_id"], "source_id": source,
                             "product": "VV_BACKSCATTER", "reason": str(exc)})
            print(f"PRODUCT-SKIP {obs['scene_id']} VV_BACKSCATTER: {exc}")
    return products


def main():
    manifest_path = Path(os.getenv("MANIFEST_INPUT","build/manifest.json"))
    data = json.loads(manifest_path.read_text())
    candidates = [x for x in data["observations"] if x.get("source_id") in
                  ("landsat-c2-l2","sentinel-2-l2a","sentinel-1-rtc")]
    candidates.sort(key=lambda x: x["acquired_at"], reverse=True)
    processed, errors, warnings = [], [], []
    seen = set()
    for obs in candidates:
        key = (obs["source_id"], obs["scene_id"])
        if key in seen: continue
        seen.add(key)
        if not asset_map(obs): continue
        try:
            results = process_observation(obs, warnings)
            if results: processed.extend(results)
        except Exception as exc:
            errors.append({"scene_id":obs["scene_id"],"source_id":obs["source_id"],
                           "error":f"{type(exc).__name__}: {str(exc)[:220]}"})
            print(f"PROCESS-FAIL {obs['source_id']} {obs['scene_id']}: {type(exc).__name__}: {exc}")
        if len({x["observation_id"] for x in processed}) >= MAX_SCENES: break
    products_dir = OUT / "products"
    products_dir.mkdir(parents=True, exist_ok=True)
    (products_dir/"index.json").write_text(json.dumps(
        {"generated_at":utc_now(),"processing_version":VERSION,
         "processed_count":len(processed),
         "processed_scene_count":len({x["observation_id"] for x in processed}),
         "products":processed,"errors":errors,
         "warning_count":len(warnings),"warnings":warnings},
        indent=2)+"\n")
    # Update only observations for which real raster output exists.
    by_id = {x["observation_id"]:x for x in processed}
    for obs in data["observations"]:
        result = by_id.get(obs["id"])
        if result:
            matching = [p for p in processed if p["observation_id"] == obs["id"]]
            obs["processed_at"] = max(p["processed_at"] for p in matching)
            obs["processing_version"] = VERSION
            obs["products"] = [{
                "product": p["product"], "units": p["units"],
                "valid_pixel_pct": p["valid_pixel_pct"], "resolution_m": p["resolution_m"],
            } for p in matching]
            obs["valid_pixel_pct"] = min(p["valid_pixel_pct"] for p in matching)
            obs["quality_flags"] = [f for f in obs.get("quality_flags",[]) if f.get("code")!="DISCOVERY_ONLY"]
            obs["quality_flags"].append({"code":"PROCESSED_RASTER","severity":"info",
                "message":"AOI raster products processed: " + ", ".join(p["product"] for p in matching)})
            obs["assets"].extend(a for p in matching for a in p["assets"])
    data["change_products"] = []
    data["before_after_pairs"] = []
    data["change_analysis_skips"] = []
    # A change product is emitted only after two processed rasters share sensor/product/grid.
    grouped = {}
    for p in processed:
        grouped.setdefault((p["source_id"],p["product"]),[]).append(p)
    for (source_id, product), items in grouped.items():
        items.sort(key=lambda x:x["acquired_at"])
        # Grid equality alone is insufficient: require same Landsat path/row,
        # Sentinel-2 tile, or Sentinel-1 relative orbit/pass metadata.
        by_geometry = {}
        for item in items:
            group = item.get("comparison_group")
            if group:
                by_geometry.setdefault(group, []).append(item)
        comparable = [group_items for group_items in by_geometry.values() if len(group_items) >= 2]
        if not comparable:
            continue
        pair_group = max(comparable, key=lambda group_items: max(x["acquired_at"] for x in group_items))
        first, last = sorted(pair_group, key=lambda x:x["acquired_at"])[-2:]
        p1 = OUT / next(a["href"] for a in first["assets"] if a["role"]=="cog")
        p2 = OUT / next(a["href"] for a in last["assets"] if a["role"]=="cog")
        with rasterio.open(p1) as a, rasterio.open(p2) as b:
            if a.shape != b.shape or a.transform != b.transform or a.crs != b.crs: continue
            x, y = a.read(1), b.read(1)
            try:
                delta, mask, delta_stats = calculate_change(x, y)
            except ValueError:
                continue
            inside_aoi = aoi_pixel_mask(a.shape, a.transform)
            mask &= inside_aoi
            if not mask.any():
                continue
            delta = np.where(mask, delta, np.nan).astype("float32")
            valid_pct = float(mask.sum() / max(int(inside_aoi.sum()), 1) * 100)
            if int(mask.sum()) < MIN_CHANGE_PIXELS:
                data["change_analysis_skips"].append({
                    "source_id": source_id, "product": product,
                    "from_scene": first["scene_id"], "to_scene": last["scene_id"],
                    "valid_pixel_count": int(mask.sum()), "required_pixel_count": MIN_CHANGE_PIXELS,
                    "reason": "Too few common valid pixels inside the study polygon for a meaningful comparison."
                })
                continue
            if valid_pct < MIN_VALID:
                data["change_analysis_skips"].append({
                    "source_id": source_id, "product": product,
                    "from_scene": first["scene_id"], "to_scene": last["scene_id"],
                    "valid_pixel_count": int(mask.sum()), "required_pixel_count": MIN_CHANGE_PIXELS,
                    "reason": f"Common valid coverage {valid_pct:.1f}% is below the {MIN_VALID:.1f}% minimum."
                })
                continue
            slug = source_id+"-"+product.lower()+"-change"
            rel = Path("assets")/"products"/"change"/(slug+".tif")
            save_raster(OUT/rel,delta,a.transform,first["resolution_m"],
                        {"method":"last minus previous","input_scenes":first["scene_id"]+","+last["scene_id"],
                         "comparison_group": first.get("comparison_group") or "",
                         "interval_days": str((datetime.fromisoformat(last["acquired_at"].replace("Z","+00:00")) -
                                               datetime.fromisoformat(first["acquired_at"].replace("Z","+00:00"))).total_seconds()/86400)})
            pngrel = rel.with_suffix(".png")
            save_preview(OUT/pngrel,delta,f"{source_id} · {product} change", "RdBu_r")
            product_entry = {"id":slug,"source_id":source_id,"product":product,
                "method":"last minus previous","from_scene":first["scene_id"],"to_scene":last["scene_id"],
                "from_date":first["acquired_at"],"to_date":last["acquired_at"],
                "valid_pixel_pct":round(valid_pct,3),
                "valid_pixel_count": int(mask.sum()),
                "required_pixel_count": MIN_CHANGE_PIXELS,
                "units": first["units"], "statistics": delta_stats,
                "comparison_group": first.get("comparison_group"),
                "co_registration_status": "not_independently_assessed",
                "noise_floor_status": "not_estimated_from_stable_reference_targets",
                "assets":[{"id":slug+"-raster","role":"change","href":rel.as_posix(),
                           "media_type":"image/tiff","title":"Difference raster"},
                          {"id":slug+"-preview","role":"preview","href":pngrel.as_posix(),
                           "media_type":"image/png","title":"Difference preview"}],
                "validation_status":"exploratory_only",
                "caveat":"Exploratory pixel-value difference only. Same grid and same tile/orbit do not prove sub-pixel co-registration or physical environmental change. Statistics describe the raster difference, not validated environmental change."}
            data["change_products"].append(product_entry)
            data["before_after_pairs"].append({"id":slug,"source_id":source_id,
                "before_scene_id":first["scene_id"],"after_scene_id":last["scene_id"],
                "method":"same-sensor pixel-aligned same-product difference"})
    data["scientific_validation"] = {
        "temperature": {
            "status": "not_independently_validated",
            "method": "Landsat Collection 2 ST_B10; ST_QA screening only when the catalogue exposes the uncertainty asset",
            "note": "No in-situ crater-surface temperature logger or scale-matched independent reference is currently available. Some catalogue scenes do not expose ST_QA, so those products are not uncertainty-screened. Coarse MODIS/ERA5-Land context must not be treated as point validation for this small AOI."
        },
        "boundary": {
            "status": "visual_review_only",
            "method": "User-supplied GeoJSON polygon displayed over satellite imagery",
            "note": "No field-surveyed control points or authoritative surveyed crater boundary has been supplied."
        },
        "change_detection": {
            "status": "exploratory_only",
            "method": "Same-sensor, same-product, same-tile/orbit pixel differences",
            "note": "Sub-pixel co-registration, stable-target noise characterization and independent reference validation are still required."
        }
    }
    data["generated_at"] = utc_now()
    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for source_id in sorted({x["source_id"] for x in candidates}):
        source_candidates = [x for x in candidates if x["source_id"] == source_id]
        source_processed = [x for x in processed if x["source_id"] == source_id]
        source_errors = [x for x in errors if x["source_id"] == source_id]
        source_warnings = [w for w in warnings if w["source_id"] == source_id]
        run_status = "success" if not source_errors and not source_warnings else ("partial" if source_processed else "failed")
        data["pipeline_runs"].append({
            "id": f"raster-{source_id}-{run_stamp}", "source_id": source_id,
            "started_at": utc_now(), "finished_at": utc_now(), "status": run_status,
            "stage_reached": "raster_processing", "scenes_discovered": len(source_candidates),
            "scenes_published": len({x["observation_id"] for x in source_processed}), "processing_version": VERSION,
            "errors": source_errors,
            "warnings": source_warnings,
        })
    manifest_path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n")
    print(f"Raster processing complete: {len({x['observation_id'] for x in processed})} scenes, {len(processed)} raster products, {len(data['change_products'])} change products, {len(errors)} scene errors, {len(warnings)} product warnings.")
    return 0 if processed else 2


if __name__ == "__main__":
    sys.exit(main())
