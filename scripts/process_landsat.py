"""Create exploratory Landsat optical-index and surface-temperature products."""
from __future__ import annotations

import json
import os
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
DAYS_BACK = max(1, min(int(os.getenv("DAYS_BACK", "180")), 20000))
MAX_SCENES = max(1, min(int(os.getenv("MAX_SCENES", "1000")), 1000))
CLOUD_MAX = max(0.0, min(float(os.getenv("CLOUD_MAX", "35")), 100.0))
BBOX = CFG["bbox_wgs84"]
AOI = mapping(box(*BBOX))
QA_BAD_BITS = (0, 1, 2, 3, 4, 5)


def existing_processed_scene_ids(source_id: str, version_prefix: str) -> set[str]:
    manifest_path = os.getenv("EXISTING_MANIFEST")
    if not manifest_path:
        return set()
    path = Path(manifest_path)
    if not path.is_file():
        raise FileNotFoundError(f"EXISTING_MANIFEST does not exist: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(row.get("scene_id"))
        for row in data.get("observations", [])
        if row.get("source_id") == source_id
        and row.get("processed_at")
        and str(row.get("processing_version", "")).startswith(version_prefix)
        and row.get("scene_id")
    }


def qa_clear_mask(qa_pixel):
    qa_ma = np.ma.asarray(qa_pixel)
    qa_mask = np.ma.getmaskarray(qa_ma)
    qa = np.asarray(qa_ma.data, dtype=np.uint16)
    bad = np.zeros(qa.shape, dtype=bool)
    for bit in QA_BAD_BITS:
        bad |= (qa & (1 << bit)) != 0
    return ~(qa_mask | bad)


def scaled_reflectance(band):
    band_ma = np.ma.asarray(band)
    masked = np.ma.getmaskarray(band_ma)
    values = np.asarray(band_ma.data, dtype=np.float32).copy()
    values[masked] = np.nan
    return values * 0.0000275 - 0.2, masked


def normalized_difference(first, second, qa_pixel):
    """Return normalized difference, valid mask and use Landsat C2 L2 SR scaling."""
    first_ma = np.ma.asarray(first)
    second_ma = np.ma.asarray(second)
    qa_ma = np.ma.asarray(qa_pixel)
    if first_ma.shape != second_ma.shape or first_ma.shape != qa_ma.shape:
        raise ValueError("Index bands and QA_PIXEL must have identical shapes")
    a, a_mask = scaled_reflectance(first_ma)
    b, b_mask = scaled_reflectance(second_ma)
    clear = qa_clear_mask(qa_ma)
    denominator = a + b
    valid = clear & ~a_mask & ~b_mask & np.isfinite(a) & np.isfinite(b) & (np.abs(denominator) > 1e-4)
    values = np.full(a.shape, np.nan, dtype=np.float32)
    values[valid] = (a[valid] - b[valid]) / denominator[valid]
    return values, valid


def compute_mndwi(green_dn, swir_dn, qa_pixel):
    """Backward-compatible MNDWI helper used by the unit tests."""
    values, valid = normalized_difference(green_dn, swir_dn, qa_pixel)
    return values, valid


def thermal_asset_key(assets):
    """Return the Planetary Computer ST asset key for the Landsat sensor family."""
    if "lwir11" in assets:
        return "lwir11"  # Landsat 8/9: ST_B10
    if "lwir" in assets:
        return "lwir"  # Landsat 4-7: ST_B6
    return None


def compute_surface_temperature(temp_dn, temp_qa_dn, qa_pixel, max_uncertainty_k=5.0):
    """Return Landsat C2 L2 surface temperature in Celsius and a conservative valid mask.

    Landsat 8/9 ST_B10 (lwir11) and Landsat 4-7 ST_B6 (lwir) use
    DN * 0.00341802 + 149 K. The ST_QA/qa band is uncertainty in Kelvin at
    0.01 K per DN. This is land-surface temperature,
    not flame temperature or the temperature inside the gas crater.
    """
    temp_ma = np.ma.asarray(temp_dn)
    uncertainty_ma = np.ma.asarray(temp_qa_dn)
    qa_ma = np.ma.asarray(qa_pixel)
    if temp_ma.shape != uncertainty_ma.shape or temp_ma.shape != qa_ma.shape:
        raise ValueError("Landsat ST band, ST_QA and QA_PIXEL arrays must have identical shapes")

    temp_mask = np.ma.getmaskarray(temp_ma)
    uncertainty_mask = np.ma.getmaskarray(uncertainty_ma)
    temp_raw = np.asarray(temp_ma.data, dtype=np.float32)
    uncertainty_raw = np.asarray(uncertainty_ma.data, dtype=np.float32)
    temperature_c = temp_raw * 0.00341802 + 149.0 - 273.15
    uncertainty_k = uncertainty_raw * 0.01
    valid = (
        qa_clear_mask(qa_ma)
        & ~temp_mask & ~uncertainty_mask
        & (temp_raw > 0)
        & np.isfinite(temperature_c)
        & np.isfinite(uncertainty_k)
        & (uncertainty_k >= 0)
        & (uncertainty_k <= max_uncertainty_k)
    )
    values = np.full(temp_raw.shape, np.nan, dtype=np.float32)
    values[valid] = temperature_c[valid]
    return values, valid


def read_clip(asset, geom_wgs84):
    with rasterio.open(asset.href) as src:
        if src.crs is None:
            raise ValueError(f"Asset has no CRS: {asset.href}")
        geom = transform_geom("EPSG:4326", src.crs, geom_wgs84)
        data, transform = mask(src, [geom], crop=True, filled=False)
        return data[0], transform, src.crs


def select_date_spread(items):
    """Preserve all scenes when they fit; otherwise stratify across archive months."""
    from collections import defaultdict

    ordered = sorted(
        (item for item in items if getattr(item, "datetime", None) is not None),
        key=lambda item: item.datetime,
    )
    if len(ordered) <= MAX_SCENES:
        return list(reversed(ordered))

    buckets = defaultdict(list)
    for item in ordered:
        buckets[(item.datetime.year, item.datetime.month)].append(item)

    chosen = []
    selected_ids = set()
    for key in sorted(buckets):
        candidates = sorted(
            buckets[key],
            key=lambda item: (
                float((getattr(item, "properties", {}) or {}).get("eo:cloud_cover", 100.0) or 100.0),
                item.datetime,
                item.id,
            ),
        )
        item = candidates[0]
        chosen.append(item)
        selected_ids.add((item.id, item.datetime.isoformat()))
        if len(chosen) >= MAX_SCENES:
            break

    remaining = [
        item for item in ordered
        if (item.id, item.datetime.isoformat()) not in selected_ids
    ]
    capacity = max(0, MAX_SCENES - len(chosen))
    if capacity and remaining:
        if len(remaining) <= capacity:
            chosen.extend(remaining)
        else:
            indexes = np.linspace(0, len(remaining) - 1, capacity, dtype=int)
            chosen.extend(remaining[i] for i in indexes)

    return sorted(chosen, key=lambda item: item.datetime, reverse=True)
def write_cog(values, valid, transform, crs, output_path: Path, scene_id: str, product: str, units: str):
    """Write a tiled Cloud Optimized GeoTIFF and verify GDAL reports COG layout."""
    raw_path = output_path.with_name(output_path.stem + "_temporary.tif")
    profile = {
        "driver": "GTiff", "height": values.shape[0], "width": values.shape[1],
        "count": 1, "dtype": "float32", "crs": crs, "transform": transform,
        "nodata": -9999.0, "compress": "deflate", "tiled": True,
    }
    try:
        with rasterio.open(raw_path, "w", **profile) as dst:
            dst.write(np.where(valid, values, -9999.0).astype("float32"), 1)
            dst.update_tags(
                product=product,
                units=units,
                source_scene_id=scene_id,
                scientific_status="exploratory_not_independently_validated",
                qa_pixel_mask="bits 0-5",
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
        if check.tags().get("product") != product:
            raise RuntimeError("COG product tag validation failed")
    return output_path


def write_preview(values, valid, output_path: Path, title: str, units: str, vmin: float, vmax: float, cmap: str):
    display = np.ma.masked_where(~valid, values)
    fig, ax = plt.subplots(figsize=(7, 6), dpi=150)
    im = ax.imshow(display, vmin=vmin, vmax=vmax, cmap=cmap)
    ax.set_title(title)
    ax.set_axis_off()
    fig.colorbar(im, ax=ax, fraction=0.046, label=units)
    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)


class NoValidProductsError(RuntimeError):
    """A scene was read successfully but no product passed documented QA thresholds."""


def process_scene(original):
    item = planetary_computer.sign(original)
    optical_assets = ("green", "red", "nir08", "swir16", "qa_pixel")
    missing = [key for key in optical_assets if key not in item.assets]
    if missing:
        raise ValueError(f"Required optical assets missing: {', '.join(missing)}")

    clipped = {}
    base_transform = base_crs = base_shape = None
    for key in optical_assets:
        data, transform, crs = read_clip(item.assets[key], AOI)
        if base_shape is None:
            base_shape, base_transform, base_crs = data.shape, transform, crs
        elif data.shape != base_shape or transform != base_transform or crs != base_crs:
            raise ValueError(f"Clipped raster grid mismatch for asset {key}")
        clipped[key] = data

    indices = {
        "ndvi": normalized_difference(clipped["nir08"], clipped["red"], clipped["qa_pixel"]),
        "ndmi": normalized_difference(clipped["nir08"], clipped["swir16"], clipped["qa_pixel"]),
        "mndwi": normalized_difference(clipped["green"], clipped["swir16"], clipped["qa_pixel"]),
    }
    # Publish calibrated surface reflectance bands as their own temporal products.
    reflectance_products = {}
    clear = qa_clear_mask(clipped["qa_pixel"])
    for key, band in (("reflectance_red", clipped["red"]), ("reflectance_nir", clipped["nir08"])):
        values, masked = scaled_reflectance(band)
        valid = clear & ~masked & np.isfinite(values)
        reflectance_products[key] = (values, valid)
    acquired = original.datetime
    date = acquired.date().isoformat()
    stem = f"{date}_{original.id}".replace("/", "_")
    OUT.mkdir(parents=True, exist_ok=True)
    products, product_failures = {}, []

    specs = {
        "ndvi": ("NDVI", "index", -1.0, 1.0, "RdYlGn"),
        "ndmi": ("NDMI", "index", -1.0, 1.0, "BrBG"),
        "mndwi": ("MNDWI", "index", -1.0, 1.0, "BrBG"),
        "reflectance_red": ("Red surface reflectance", "reflectance fraction", -0.2, 1.0, "magma"),
        "reflectance_nir": ("NIR surface reflectance", "reflectance fraction", -0.2, 1.0, "viridis"),
    }
    for key, (values, valid) in {**indices, **reflectance_products}.items():
        valid_pct = float(valid.mean() * 100.0)
        if not np.isfinite(valid_pct) or valid_pct < 20.0:
            product_failures.append({"product": key, "error": f"Insufficient valid pixels: {valid_pct:.2f}%"})
            continue
        label, units, vmin, vmax, cmap = specs[key]
        cog_name = f"{stem}_{key}_cog.tif"
        preview_name = f"{stem}_{key}_preview.png"
        write_cog(values, valid, base_transform, base_crs, OUT / cog_name, original.id, label, units)
        write_preview(values, valid, OUT / preview_name, f"Darvaza AOI · {label} · {date}", units, vmin, vmax, cmap)
        products[key] = {
            "label": label, "units": units, "valid_pixel_pct": round(valid_pct, 2),
            "cog": cog_name, "preview": preview_name,
            "method": {
                "ndvi": "(NIR - Red) / (NIR + Red)",
                "ndmi": "(NIR - SWIR1) / (NIR + SWIR1)",
                "mndwi": "(Green - SWIR1) / (Green + SWIR1)",
            }[key] if key in {"ndvi", "ndmi", "mndwi"} else (
                "Landsat Collection 2 Level-2 scaled surface reflectance; QA_PIXEL bits 0-5 masked"
            ),
        }

    # Planetary Computer uses lwir11 for Landsat 8/9 ST_B10 and lwir for
    # Landsat 4-7 ST_B6. Both products share the documented C2 L2 scale/offset.
    thermal_key = thermal_asset_key(item.assets)
    if thermal_key is not None and "qa" in item.assets:
        try:
            temp, temp_transform, temp_crs = read_clip(item.assets[thermal_key], AOI)
            temp_qa, qa_transform, qa_crs = read_clip(item.assets["qa"], AOI)
            if temp.shape != clipped["qa_pixel"].shape or temp_qa.shape != temp.shape:
                raise ValueError("Thermal/uncertainty/QA pixel grids do not match")
            if temp_transform != base_transform or qa_transform != base_transform or temp_crs != base_crs or qa_crs != base_crs:
                raise ValueError("Thermal/uncertainty grid alignment does not match optical grid")
            lst, lst_valid = compute_surface_temperature(temp, temp_qa, clipped["qa_pixel"])
            lst_pct = float(lst_valid.mean() * 100.0)
            if lst_pct >= 20.0:
                cog_name = f"{stem}_lst_cog.tif"
                preview_name = f"{stem}_lst_preview.png"
                write_cog(lst, lst_valid, base_transform, base_crs, OUT / cog_name, original.id, "LAND_SURFACE_TEMPERATURE", "degrees_Celsius")
                write_preview(lst, lst_valid, OUT / preview_name, f"Darvaza AOI · Land Surface Temperature · {date}", "°C", 0.0, 70.0, "inferno")
                valid_temperatures = lst[lst_valid].astype(np.float64)
                temperature_stats = {
                    "min": round(float(np.min(valid_temperatures)), 2),
                    "p10": round(float(np.percentile(valid_temperatures, 10)), 2),
                    "median": round(float(np.median(valid_temperatures)), 2),
                    "mean": round(float(np.mean(valid_temperatures)), 2),
                    "p90": round(float(np.percentile(valid_temperatures, 90)), 2),
                    "max": round(float(np.max(valid_temperatures)), 2),
                    "valid_pixel_count": int(valid_temperatures.size),
                    "units": "°C",
                    "measurement": "land_surface_temperature",
                    "interpretation": "AOI pixel distribution; not flame or crater-core temperature",
                }
                products["lst"] = {
                    "label": "Land surface temperature", "units": "°C",
                    "valid_pixel_pct": round(lst_pct, 2),
                    "statistics": temperature_stats,
                    "cog": cog_name, "preview": preview_name,
                    "method": "Landsat C2 L2 ST_B10/lwir11 or ST_B6/lwir scale/offset; ST_QA <= 5 K; QA_PIXEL bits 0-5 masked",
                }
            else:
                product_failures.append({"product": "lst", "error": f"Insufficient valid thermal pixels: {lst_pct:.2f}%"})
        except Exception as exc:
            product_failures.append({"product": "lst", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
    else:
        product_failures.append({"product": "lst", "error": "Sensor-appropriate ST_B10/lwir11 or ST_B6/lwir, or ST_QA/qa asset unavailable"})

    if not products:
        details = "; ".join(
            f"{issue.get('product', 'product')}: {issue.get('error', 'rejected')}"
            for issue in product_failures
        ) or "No product passed the configured quality thresholds"
        raise NoValidProductsError(details)
    optical_valid = [v["valid_pixel_pct"] for k, v in products.items() if k in {"ndvi", "ndmi", "mndwi"}]
    return {
        "scene_id": original.id,
        "acquired_at": acquired.isoformat(),
        "cloud_cover_pct": original.properties.get("eo:cloud_cover"),
        "valid_pixel_pct": round(min(optical_valid), 2) if optical_valid else None,
        "products": products,
        "product_failures": product_failures,
        "status": "exploratory_environmental_products",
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
        max_items=10000,
    )
    existing = existing_processed_scene_ids("landsat-c2-l2", "landsat-environmental/")
    chosen = select_date_spread([item for item in search.items() if item.id not in existing])
    if not chosen:
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "aoi": CFG,
            "stage": "landsat_optical_and_surface_temperature_screening",
            "scientific_status": "exploratory_not_independently_validated",
            "selected_count": 0, "processed_count": 0, "failed_count": 0,
            "results": [], "failures": [],
            "limitations": ["No unprocessed Landsat scenes were found in the requested lookback window."],
        }
        (OUT / "processing-report.json").write_text(json.dumps(report, indent=2) + "\\n")
        print("NO NEW LANDSAT SCENES: all catalogue acquisitions in the lookback window are already processed.")
        return

    results, failures, rejected_scenes = [], [], []
    for original in chosen:
        try:
            result = process_scene(original)
            results.append(result)
            print(f"PROCESSED {original.id}: {len(result['products'])} products")
            for key, product in result["products"].items():
                print(f"  {key.upper()}: {product['valid_pixel_pct']:.2f}% valid")
            for issue in result["product_failures"]:
                print(f"  SKIPPED {issue['product']}: {issue['error']}")
        except NoValidProductsError as exc:
            rejected_scenes.append({
                "scene_id": original.id,
                "reason": str(exc)[:1000],
            })
            print(f"QUALITY REJECTED {original.id}: {str(exc)[:500]}")
        except Exception as exc:
            failures.append({
                "scene_id": original.id,
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            })
            print(f"SKIPPED SCENE {original.id}: {type(exc).__name__}: {str(exc)[:160]}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "aoi": CFG,
        "stage": "landsat_optical_and_surface_temperature_screening",
        "scientific_status": "exploratory_not_independently_validated",
        "selected_count": len(chosen),
        "processed_count": len(results),
        "failed_count": len(failures),
        "quality_rejected_count": len(rejected_scenes),
        "results": results,
        "failures": failures,
        "quality_rejections": rejected_scenes,
        "limitations": [
            "NDVI, NDMI and MNDWI are spectral indices, not crater-boundary measurements.",
            "Landsat ST_B10 (Landsat 8/9) or ST_B6 (Landsat 4-7) is land-surface temperature, not flame temperature or the temperature inside the gas crater.",
            "The thermal product is 30 m grid data with mixed-pixel limitations; the crater is smaller than a typical thermal pixel.",
            "No surface-change claim is made by this single-scene stage.",
            "QA_PIXEL and ST_QA screening do not replace visual review or independent validation.",
            "The AOI is an approximate bounding box, not a surveyed crater boundary.",
        ],
    }
    (OUT / "processing-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    product_total = sum(len(row["products"]) for row in results)
    print(f"REPORT: {len(results)} scenes, {product_total} products, {len(failures)} failed scenes")
    if not results and failures:
        # A small number of transient signed-URL/provider failures must not abort
        # the entire multi-sensor archive when the remaining candidates were
        # explicitly screened and rejected by QA. Keep the per-scene failures in
        # the report and let Sentinel/MODIS plus previously published Landsat
        # products continue through pair generation.
        failure_ratio = len(failures) / max(1, len(chosen))
        if not rejected_scenes or failure_ratio >= 0.25:
            raise RuntimeError(
                f"No new Landsat scene produced a valid raster; {len(failures)} scene(s) "
                f"had processing errors out of {len(chosen)} selected. See processing-report.json."
            )
        print(
            f"LANDSAT PARTIAL: {len(failures)} transient scene error(s), "
            f"{len(rejected_scenes)} QA rejections, no new publishable scenes. "
            "Continuing with other sensors and previously published Landsat products."
        )
    if not results and rejected_scenes:
        print(
            f"NO NEW PUBLISHABLE LANDSAT PRODUCTS: {len(rejected_scenes)} scene(s) failed documented QA thresholds; "
            "details are recorded in processing-report.json. Existing archive products remain available."
        )


if __name__ == "__main__":
    main()
