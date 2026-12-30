"""Build honest, co-registered Landsat before/after spectral-change products.

Inputs are single-scene COGs from process_landsat.py. Outputs are exploratory
index-difference products only; they are not crater-boundary or fire-temperature
measurements. A pair is emitted only when both dates share sufficient valid
coverage on a common metric grid.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from affine import Affine
from pyproj import Transformer
from rasterio.warp import reproject, transform_bounds
from rasterio.shutil import copy as rio_copy

TARGET_CRS = "EPSG:32640"
RESOLUTION_M = 30.0
MIN_GAP_DAYS = 30
MIN_COMMON_VALID_PCT = 20.0
PRODUCTS = {
    "ndvi": ("NDVI", -1.0, 1.0, "RdYlGn"),
    "ndmi": ("NDMI", -1.0, 1.0, "BrBG"),
    "mndwi": ("MNDWI", -1.0, 1.0, "BrBG"),
    "lst": ("Land surface temperature", -20.0, 80.0, "inferno"),
}


def _read_on_grid(path: Path, shape: tuple[int, int], transform, target_crs: str):
    with rasterio.open(path) as src:
        if src.crs is None:
            raise ValueError(f"Missing CRS: {path}")
        source = src.read(1, masked=True)
        values = np.asarray(source.filled(np.nan), dtype=np.float32)
        valid_src = (~np.ma.getmaskarray(source) & np.isfinite(values)).astype(np.uint8)
        aligned = np.full(shape, np.nan, dtype=np.float32)
        valid = np.zeros(shape, dtype=np.uint8)
        reproject(
            values, aligned,
            src_transform=src.transform, src_crs=src.crs,
            dst_transform=transform, dst_crs=target_crs,
            src_nodata=np.nan, dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
        reproject(
            valid_src, valid,
            src_transform=src.transform, src_crs=src.crs,
            dst_transform=transform, dst_crs=target_crs,
            src_nodata=0, dst_nodata=0,
            resampling=Resampling.nearest,
        )
        return aligned, (valid > 0) & np.isfinite(aligned)


def _common_grid(paths: list[Path]):
    bounds = []
    for path in paths:
        with rasterio.open(path) as src:
            if src.crs is None:
                raise ValueError(f"Missing CRS: {path}")
            bounds.append(transform_bounds(src.crs, TARGET_CRS, *src.bounds, densify_pts=21))
    left = max(b[0] for b in bounds)
    bottom = max(b[1] for b in bounds)
    right = min(b[2] for b in bounds)
    top = min(b[3] for b in bounds)
    if right <= left or top <= bottom:
        raise ValueError("Scenes have no overlapping footprint after reprojection")
    left = np.ceil(left / RESOLUTION_M) * RESOLUTION_M
    top = np.floor(top / RESOLUTION_M) * RESOLUTION_M
    width = int(np.floor((right - left) / RESOLUTION_M))
    height = int(np.floor((top - bottom) / RESOLUTION_M))
    if width < 2 or height < 2:
        raise ValueError("Common footprint is too small for comparison")
    return (height, width), from_origin(left, top, RESOLUTION_M, RESOLUTION_M)


def _write_cog(values, valid, transform, output: Path, tags: dict):
    temp = output.with_name(output.stem + "_raw.tif")
    profile = {
        "driver": "GTiff", "height": values.shape[0], "width": values.shape[1],
        "count": 1, "dtype": "float32", "crs": TARGET_CRS,
        "transform": transform, "nodata": -9999.0,
        "compress": "deflate", "tiled": True,
    }
    try:
        with rasterio.open(temp, "w", **profile) as dst:
            dst.write(np.where(valid, values, -9999.0).astype("float32"), 1)
            dst.update_tags(**tags)
        rio_copy(temp, output, driver="COG", compress="DEFLATE",
                 blocksize=512, overview_resampling="NEAREST")
    finally:
        temp.unlink(missing_ok=True)
    with rasterio.open(output) as check:
        if check.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") != "COG":
            raise RuntimeError(f"COG validation failed: {output}")
        if check.crs.to_string() != TARGET_CRS or check.nodata != -9999.0:
            raise RuntimeError(f"COG grid/NoData validation failed: {output}")


def _write_triptych(before, after, delta, valid, spec, before_date, after_date, output, transform=None):
    label, vmin, vmax, cmap = spec
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.4), dpi=140)
    for ax, values, title, lo, hi, palette in (
        (axes[0], before, f"Before · {before_date}", vmin, vmax, cmap),
        (axes[1], after, f"After · {after_date}", vmin, vmax, cmap),
        (axes[2], delta, "Difference · after − before", -0.5 if label != "Land surface temperature" else -15,
         0.5 if label != "Land surface temperature" else 15, "RdBu_r"),
    ):
        image = ax.imshow(np.ma.masked_where(~valid, values), vmin=lo, vmax=hi, cmap=palette)
        if transform is not None:
            cx, cy = Transformer.from_crs("EPSG:4326", TARGET_CRS, always_xy=True).transform(58.43933, 40.25258)
            col = (cx - transform.c) / transform.a
            row = (cy - transform.f) / transform.e
            if 0 <= col < values.shape[1] and 0 <= row < values.shape[0]:
                ax.scatter([col], [row], marker="+", s=75, linewidths=1.8, color="#f2bd56", zorder=5)
        ax.set_title(title, fontsize=9)
        ax.set_axis_off()
        fig.colorbar(image, ax=ax, fraction=0.046, pad=0.03)
    fig.suptitle(f"Darvaza AOI · exploratory {label} comparison", fontsize=12)
    fig.tight_layout()
    fig.savefig(output, bbox_inches="tight")
    plt.close(fig)


def _crater_preview_window(values, valid, transform):
    # A 3 km x 3 km window centred on the Darvaza crater keeps the preview
    # focused on the feature while full-AOI COGs remain unchanged.
    x, y = Transformer.from_crs("EPSG:4326", TARGET_CRS, always_xy=True).transform(58.43933, 40.25258)
    radius = 1500.0
    col0 = max(0, int(np.floor((x - radius - transform.c) / transform.a)))
    col1 = min(values.shape[1], int(np.ceil((x + radius - transform.c) / transform.a)))
    row0 = max(0, int(np.floor((transform.f - (y + radius)) / -transform.e)))
    row1 = min(values.shape[0], int(np.ceil((transform.f - (y - radius)) / -transform.e)))
    if col1 <= col0 or row1 <= row0:
        return values, valid, transform, False
    cropped_values = values[row0:row1, col0:col1]
    cropped_valid = valid[row0:row1, col0:col1]
    cropped_transform = transform * Affine.translation(col0, row0)
    return cropped_values, cropped_valid, cropped_transform, True


def _write_layer_preview(values, valid, output: Path, title: str, spec, transform=None, delta=False):
    label, vmin, vmax, cmap = spec
    if delta:
        # A Leaflet imageOverlay must contain only the georeferenced pixels.
        # Titles, axes and colour bars belong in the HTML legend below the map.
        if not np.asarray(valid, dtype=bool).any():
            raise ValueError("Cannot render a delta preview without common valid pixels")
        finite = np.asarray(values, dtype=np.float32)[np.asarray(valid, dtype=bool)]
        limit = float(np.nanpercentile(np.abs(finite), 98))
        if not np.isfinite(limit) or limit <= 0:
            limit = 1.0
        norm = matplotlib.colors.Normalize(vmin=-limit, vmax=limit, clip=True)
        rgba = matplotlib.colormaps["RdBu_r"](norm(np.nan_to_num(values, nan=0.0)))
        rgba[..., 3] = np.where(valid, 0.92, 0.0)
        output.parent.mkdir(parents=True, exist_ok=True)
        plt.imsave(output, rgba)
        return limit
    fig, ax = plt.subplots(figsize=(6, 5), dpi=140)
    image = ax.imshow(np.ma.masked_where(~valid, values), vmin=vmin, vmax=vmax, cmap=cmap)
    if transform is not None:
        cx, cy = Transformer.from_crs("EPSG:4326", TARGET_CRS, always_xy=True).transform(58.43933, 40.25258)
        col = (cx - transform.c) / transform.a
        row = (cy - transform.f) / transform.e
        if 0 <= col < values.shape[1] and 0 <= row < values.shape[0]:
            ax.scatter([col], [row], marker="+", s=75, linewidths=1.8, color="#f2bd56", zorder=5)
    ax.set_title(title, fontsize=10)
    ax.set_axis_off()
    fig.colorbar(image, ax=ax, fraction=0.046, pad=0.03, label="°C" if label == "Land surface temperature" else "index")
    fig.tight_layout()
    fig.savefig(output, bbox_inches="tight")
    plt.close(fig)
    return None


def _quadrant_change_summary(delta, valid, transform):
    """Summarize signed raster change by compass sector around Darvaza.

    Positive/negative areas describe pixels with positive/negative index or
    surface-temperature differences. They are not crater expansion areas.
    """
    center_x, center_y = Transformer.from_crs(
        "EPSG:4326", TARGET_CRS, always_xy=True
    ).transform(58.43933, 40.25258)
    center_col = (center_x - transform.c) / transform.a
    center_row = (center_y - transform.f) / transform.e
    rows, cols = np.indices(delta.shape)
    dx = (cols - center_col) * RESOLUTION_M
    dy = (center_row - rows) * RESOLUTION_M
    horizontal = np.abs(dx) > np.abs(dy)
    # Restrict the directional summary to a 3 km × 3 km window centred
    # on the crater; full-AOI differences remain available in the COGs.
    local_window = (np.abs(dx) <= 1500.0) & (np.abs(dy) <= 1500.0)
    sectors = {
        "north": local_window & (dy >= 0) & ~horizontal,
        "east": local_window & (dx > 0) & horizontal,
        "south": local_window & (dy < 0) & ~horizontal,
        "west": local_window & (dx <= 0) & horizontal,
    }
    output = {}
    for name, sector in sectors.items():
        selected = sector & valid & np.isfinite(delta)
        values = delta[selected].astype(np.float64)
        if values.size == 0:
            output[name] = {"pixel_count": 0}
            continue
        positive = int(np.count_nonzero(values > 0))
        negative = int(np.count_nonzero(values < 0))
        count = int(values.size)
        output[name] = {
            "pixel_count": count,
            "mean_delta": round(float(np.mean(values)), 4),
            "median_delta": round(float(np.median(values)), 4),
            "positive_change_pct": round(positive / count * 100.0, 2),
            "negative_change_pct": round(negative / count * 100.0, 2),
            "positive_change_area_km2": round(positive * RESOLUTION_M ** 2 / 1_000_000, 4),
            "negative_change_area_km2": round(negative * RESOLUTION_M ** 2 / 1_000_000, 4),
        }
    return {
        "units": "product_native_units",
        "spatial_extent": "3 km x 3 km window centred on Darvaza crater",
        "sectors": output,
        "interpretation": "Signed pixel differences by compass sector within the local 3 km x 3 km window; not crater-rim displacement or expansion area.",
    }


def build_pairs(report_path: Path, source_dir: Path, output_dir: Path) -> dict:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rows = sorted(
        report.get("results", []),
        key=lambda row: row.get("acquired_at", ""),
    )
    pairs, skipped = [], []
    output_dir.mkdir(parents=True, exist_ok=True)
    for before, after in zip(rows, rows[1:]):
        before_dt = datetime.fromisoformat(before["acquired_at"].replace("Z", "+00:00"))
        after_dt = datetime.fromisoformat(after["acquired_at"].replace("Z", "+00:00"))
        gap = (after_dt - before_dt).days
        if gap < MIN_GAP_DAYS:
            skipped.append({"before": before["scene_id"], "after": after["scene_id"],
                            "reason": f"Temporal gap {gap} days is below {MIN_GAP_DAYS}"})
            continue
        for key, spec in PRODUCTS.items():
            b_product = before.get("products", {}).get(key)
            a_product = after.get("products", {}).get(key)
            if not b_product or not a_product:
                continue
            b_path, a_path = source_dir / b_product["cog"], source_dir / a_product["cog"]
            if not b_path.is_file() or not a_path.is_file():
                skipped.append({"product": key, "reason": "Input COG missing"})
                continue
            try:
                shape, transform = _common_grid([b_path, a_path])
                b_values, b_valid = _read_on_grid(b_path, shape, transform, TARGET_CRS)
                a_values, a_valid = _read_on_grid(a_path, shape, transform, TARGET_CRS)
                common = b_valid & a_valid
                valid_pct = float(common.mean() * 100.0)
                if valid_pct < MIN_COMMON_VALID_PCT:
                    skipped.append({"product": key, "before": before["scene_id"],
                                    "after": after["scene_id"],
                                    "reason": f"Common valid coverage {valid_pct:.2f}% below threshold"})
                    continue
                delta = a_values - b_values
                spatial_change_summary = _quadrant_change_summary(delta, common, transform)
                spatial_change_summary["units"] = "°C" if key == "lst" else "index"
                stem = f"{before_dt.date()}_{after_dt.date()}_{key}"
                tags = {
                    "product": f"{key.upper()}_EXPLORATORY_DIFFERENCE",
                    "units": "degrees_Celsius" if key == "lst" else "index",
                    "before_scene_id": before["scene_id"],
                    "after_scene_id": after["scene_id"],
                    "before_date": before_dt.date().isoformat(),
                    "after_date": after_dt.date().isoformat(),
                    "common_valid_pixel_pct": f"{valid_pct:.2f}",
                    "scientific_status": "exploratory_not_independently_validated",
                    "interpretation": "continuous spectral-index difference; not a confirmed physical change",
                }
                files = {}
                for suffix, values in (("before", b_values), ("after", a_values), ("delta", delta)):
                    name = f"{stem}_{suffix}.tif"
                    _write_cog(values, common, transform, output_dir / name, tags)
                    files[suffix] = name
                preview_values, preview_valid, preview_transform, crater_crop = _crater_preview_window(
                    b_values, common, transform
                )
                after_preview_values, after_preview_valid, _, _ = _crater_preview_window(
                    a_values, common, transform
                )
                delta_preview_values, delta_preview_valid, _, _ = _crater_preview_window(
                    delta, common, transform
                )
                preview = f"{stem}_comparison.png"
                _write_triptych(preview_values, after_preview_values, delta_preview_values,
                                preview_valid & after_preview_valid & delta_preview_valid, spec,
                                before_dt.date().isoformat(), after_dt.date().isoformat(),
                                output_dir / preview, preview_transform)
                layer_previews = {
                    "before": f"{stem}_before.png",
                    "after": f"{stem}_after.png",
                    "delta": f"{stem}_delta.png",
                }
                _write_layer_preview(preview_values, preview_valid, output_dir / layer_previews["before"],
                                     f"{spec[0]} · {before_dt.date().isoformat()}", spec, preview_transform)
                _write_layer_preview(after_preview_values, after_preview_valid, output_dir / layer_previews["after"],
                                     f"{spec[0]} · {after_dt.date().isoformat()}", spec, preview_transform)
                delta_scale_limit = _write_layer_preview(delta_preview_values, delta_preview_valid, output_dir / layer_previews["delta"],
                                     f"{spec[0]} difference · after − before", spec, preview_transform, delta=True)
                pairs.append({
                    "id": stem,
                    "product": key,
                    "label": spec[0],
                    "before_scene_id": before["scene_id"],
                    "after_scene_id": after["scene_id"],
                    "before_date": before_dt.date().isoformat(),
                    "after_date": after_dt.date().isoformat(),
                    "temporal_gap_days": gap,
                    "crs": TARGET_CRS,
                    "resolution_m": RESOLUTION_M,
                    "preview_focus": "Darvaza crater · 3 km × 3 km when within common footprint",
                    "preview_crater_center_wgs84": [58.43933, 40.25258],
                    "preview_crater_crop_applied": crater_crop,
                    "common_valid_pixel_pct": round(valid_pct, 2),
                    "delta_scale_limit_98pct": round(float(delta_scale_limit), 6),
                    "spatial_change_summary": spatial_change_summary,
                    "files": files,
                    "preview": preview,
                    "layer_previews": layer_previews,
                    "scientific_status": "exploratory_not_independently_validated",
                })
            except Exception as exc:
                skipped.append({"product": key, "before": before["scene_id"],
                                "after": after["scene_id"],
                                "reason": f"{type(exc).__name__}: {str(exc)[:180]}"})
    result = {
        "generated_at": report.get("generated_at"),
        "stage": "landsat_co_registered_before_after_screening",
        "scientific_status": "exploratory_not_independently_validated",
        "pair_count": len(pairs),
        "pairs": pairs,
        "skipped": skipped,
        "limitations": [
            "Differences are continuous spectral-index or land-surface-temperature screening signals, not proof of crater growth, fire intensity, or causal environmental change.",
            "Only pixels valid on both dates are compared; coverage is reported and no-data is not interpreted as no change.",
            "Season, illumination, atmospheric residuals, surface moisture, sensor differences, and mixed pixels can affect the differences.",
            "Landsat surface temperature is not flame or crater-core temperature.",
            "Independent validation and expert review are required before quantitative claims.",
        ],
    }
    (output_dir / "before-after-report.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, default=Path("build/processing/processing-report.json"))
    parser.add_argument("--source-dir", type=Path, default=Path("build/processing"))
    parser.add_argument("--output-dir", type=Path, default=Path("build/processing/change"))
    args = parser.parse_args()
    result = build_pairs(args.report, args.source_dir, args.output_dir)
    print(f"BEFORE/AFTER PAIRS: {result['pair_count']}; skipped candidates: {len(result['skipped'])}")
    if not result["pair_count"]:
        print("No pair passed common-footprint and valid-coverage checks; no change products published.")


if __name__ == "__main__":
    main()
