#!/usr/bin/env python3
"""Create sparse repeat-track ICESat-2 ATL08 terrain comparisons for Darvaza.

ATL08 provides 100 m along-track terrain estimates, not a continuous DEM.
Only same-RGT, same-beam, spatially matched segments are compared; unmatched
areas are never interpolated.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import h5py
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import requests
from pyproj import Transformer
from scipy.spatial import cKDTree

CMR_URL = "https://cmr.earthdata.nasa.gov/search/granules.json"
BEAMS = ("gt1l", "gt1r", "gt2l", "gt2r", "gt3l", "gt3r")
MIN_MATCHED_SEGMENTS = 5
MAX_MATCH_DISTANCE_M = 60.0
MAX_UNCERTAINTY_M = 2.0
MIN_TERRAIN_PHOTONS = 5
MAX_ABS_SLOPE = 1.0


def utc(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def cmr_url(entry: dict) -> str | None:
    for link in entry.get("links", []):
        href = str(link.get("href") or "")
        if href.startswith("https://") and href.lower().split("?")[0].endswith(".h5"):
            return href
    for item in entry.get("umm", {}).get("RelatedUrls", []):
        href = str(item.get("URL") or "")
        if item.get("Type") == "GET DATA" and href.startswith("https://") and href.lower().split("?")[0].endswith(".h5"):
            return href
    return None


def search_granules(bbox: list[float], start_date: str, end_date: str) -> list[dict]:
    params = [
        ("short_name", "ATL08"), ("version", "007"),
        ("bounding_box", ",".join(str(v) for v in bbox)),
        ("temporal[]", f"{start_date}T00:00:00Z,{end_date}T23:59:59Z"),
        ("page_size", "200"), ("sort_key[]", "start_date"),
    ]
    response = requests.get(CMR_URL, params=params, timeout=90)
    response.raise_for_status()
    entries = response.json().get("feed", {}).get("entry", [])
    rows = []
    for entry in entries:
        url = cmr_url(entry)
        stamp = entry.get("time_start") or entry.get("umm", {}).get("TemporalExtent", {}).get("RangeDateTime", {}).get("BeginningDateTime")
        if not stamp:
            match = re.search(r"ATL08_(\d{14})_", str(entry.get("producer_granule_id") or ""))
            if match:
                stamp = datetime.strptime(match.group(1), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).isoformat()
        if url and stamp:
            rows.append({
                "id": str(entry.get("producer_granule_id") or entry.get("title") or Path(urlparse(url).path).name),
                "url": url,
                "acquired_at": utc(stamp).isoformat().replace("+00:00", "Z"),
            })
    return rows


def download(row: dict, cache: Path, token: str) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / Path(urlparse(row["url"]).path).name
    if target.is_file() and target.stat().st_size > 10000:
        return target
    temp = target.with_suffix(target.suffix + ".part")
    with requests.get(row["url"], headers={"Authorization": f"Bearer {token}"},
                      stream=True, timeout=(45, 240), allow_redirects=True) as response:
        response.raise_for_status()
        with temp.open("wb") as stream:
            for chunk in response.iter_content(1024 * 1024):
                if chunk:
                    stream.write(chunk)
    if not temp.is_file() or temp.stat().st_size <= 10000:
        temp.unlink(missing_ok=True)
        raise RuntimeError("ATL08 download was empty or unexpectedly small")
    temp.replace(target)
    return target


def first_scalar(value):
    if value is None:
        return None
    arr = np.asarray(value).reshape(-1)
    return int(arr[0]) if arr.size else None


def extract_points(path: Path, granule: dict, bbox: list[float], to_utm: Transformer) -> list[dict]:
    west, south, east, north = bbox
    year = utc(granule["acquired_at"]).year
    output = []
    with h5py.File(path, "r") as data:
        rgt = first_scalar(data.get("orbit_info/rgt"))
        if rgt is None:
            raise ValueError("ATL08 orbit_info/rgt is missing")
        for beam in BEAMS:
            group = data.get(f"{beam}/land_segments")
            if group is None or "terrain" not in group:
                continue
            terrain = group["terrain"]
            needed = ("h_te_best_fit", "h_te_uncertainty", "n_te_photons")
            if any(name not in terrain for name in needed) or any(name not in group for name in ("latitude", "longitude")):
                continue
            lat = np.asarray(group["latitude"], dtype=float)
            lon = np.asarray(group["longitude"], dtype=float)
            elev = np.asarray(terrain["h_te_best_fit"], dtype=float)
            unc = np.asarray(terrain["h_te_uncertainty"], dtype=float)
            photons = np.asarray(terrain["n_te_photons"], dtype=float)
            slope = np.asarray(terrain["terrain_slope"], dtype=float) if "terrain_slope" in terrain else np.zeros_like(elev)
            n = min(map(len, (lat, lon, elev, unc, photons, slope)))
            lat, lon, elev, unc, photons, slope = (x[:n] for x in (lat, lon, elev, unc, photons, slope))
            valid = (
                np.isfinite(lat) & np.isfinite(lon) & np.isfinite(elev)
                & np.isfinite(unc) & (unc >= 0) & (unc <= MAX_UNCERTAINTY_M)
                & np.isfinite(photons) & (photons >= MIN_TERRAIN_PHOTONS)
                & np.isfinite(slope) & (np.abs(slope) <= MAX_ABS_SLOPE)
                & (lon >= west) & (lon <= east) & (lat >= south) & (lat <= north)
            )
            if not valid.any():
                continue
            ids = np.asarray(group["segment_id_beg"]).reshape(-1)[:n] if "segment_id_beg" in group else np.arange(n)
            x, y = to_utm.transform(lon[valid], lat[valid])
            valid_ids = np.flatnonzero(valid)
            for j, (xx, yy, la, lo, hh, uu, pp) in enumerate(zip(x, y, lat[valid], lon[valid], elev[valid], unc[valid], photons[valid])):
                output.append({
                    "x": float(xx), "y": float(yy), "lat": float(la), "lon": float(lo),
                    "elevation_m": float(hh), "uncertainty_m": float(uu),
                    "terrain_photons": int(pp), "segment_id": int(ids[valid_ids[j]]),
                    "rgt": int(rgt), "beam": beam, "year": year,
                    "acquired_at": granule["acquired_at"], "scene_id": granule["id"],
                })
    return output


def match_points(before: list[dict], after: list[dict]) -> list[tuple[int, int, float]]:
    if not before or not after:
        return []
    target = np.asarray([(p["x"], p["y"]) for p in after], dtype=float)
    source = np.asarray([(p["x"], p["y"]) for p in before], dtype=float)
    distances, indices = cKDTree(target).query(source, k=1, distance_upper_bound=MAX_MATCH_DISTANCE_M)
    candidates = sorted(
        (float(d), i, int(j)) for i, (d, j) in enumerate(zip(distances, indices))
        if np.isfinite(d) and j < len(after)
    )
    used, matches = set(), []
    for distance, i, j in candidates:
        if j not in used:
            used.add(j)
            matches.append((i, j, distance))
    return matches


def create_pair(pair_id: str, before: list[dict], after: list[dict],
                matches: list[tuple[int, int, float]], dataset_root: Path,
                to_wgs84: Transformer) -> dict:
    out = dataset_root / "assets/elevation-temporal"
    out.mkdir(parents=True, exist_ok=True)
    before_rows = [before[i] for i, _, _ in matches]
    after_rows = [after[j] for _, j, _ in matches]
    delta = np.asarray([b["elevation_m"] - a["elevation_m"] for a, b in zip(before_rows, after_rows)], dtype=float)
    # Positive delta is after minus before.
    delta = -delta
    lon, lat = to_wgs84.transform(
        [p["x"] for p in before_rows], [p["y"] for p in before_rows]
    )
    lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
    west, east = float(lon.min() - 0.0015), float(lon.max() + 0.0015)
    south, north = float(lat.min() - 0.0015), float(lat.max() + 0.0015)
    preview = out / f"{pair_id}_delta_preview.png"
    limit = max(0.25, float(np.percentile(np.abs(delta), 98)))
    fig, ax = plt.subplots(figsize=(6, 6), dpi=160)
    ax.scatter(lon, lat, c=delta, cmap="RdBu_r", vmin=-limit, vmax=limit, s=22, linewidths=0)
    ax.set_xlim(west, east)
    ax.set_ylim(south, north)
    ax.set_axis_off()
    fig.subplots_adjust(0, 0, 1, 1)
    fig.savefig(preview, transparent=True, dpi=160, pad_inches=0)
    plt.close(fig)

    geojson = out / f"{pair_id}_matched_segments.geojson"
    features = []
    for b, a, d, distance in zip(before_rows, after_rows, delta, [m[2] for m in matches]):
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [b["lon"], b["lat"]]},
            "properties": {
                "before_elevation_m": b["elevation_m"], "after_elevation_m": a["elevation_m"],
                "delta_m": float(d), "match_distance_m": float(distance),
                "before_uncertainty_m": b["uncertainty_m"], "after_uncertainty_m": a["uncertainty_m"],
                "before_segment_id": b["segment_id"], "after_segment_id": a["segment_id"],
            },
        })
    geojson.write_text(json.dumps({"type": "FeatureCollection", "features": features}, indent=2) + "\n", encoding="utf-8")
    first, second = before_rows[0], after_rows[0]
    return {
        "id": pair_id, "product": "elevation", "label": "ICESat-2 ATL08 repeat-track terrain height",
        "source_id": "icesat-2-atl08",
        "before_scene_id": first["scene_id"], "after_scene_id": second["scene_id"],
        "before_date": first["acquired_at"][:10], "after_date": second["acquired_at"][:10],
        "before_acquired_at": first["acquired_at"], "after_acquired_at": second["acquired_at"],
        "resolution_m": 100, "units": "m",
        "mean_delta": round(float(np.mean(delta)), 3), "median_delta": round(float(np.median(delta)), 3),
        "positive_change_pct": round(float((delta > 0).mean() * 100), 2),
        "negative_change_pct": round(float((delta < 0).mean() * 100), 2),
        "common_valid_segment_count": len(matches),
        "median_match_distance_m": round(float(np.median([m[2] for m in matches])), 2),
        "median_before_uncertainty_m": round(float(np.median([p["uncertainty_m"] for p in before_rows])), 3),
        "median_after_uncertainty_m": round(float(np.median([p["uncertainty_m"] for p in after_rows])), 3),
        "track_reference_ground_track": first["rgt"], "beam": first["beam"],
        "change_method": "same_RGT_same_beam_nearest_spatial_segment_difference",
        "comparison_basis": "Same ICESat-2 reference ground track and beam; nearest terrain segments within 60 m.",
        "scientific_status": "exploratory_altimetry_track_comparison_not_continuous_surface",
        "spatial_extent": "Sparse 100 m along-track ATL08 terrain segments; not a continuous DEM or crater-wide surface.",
        "preview_bounds_wgs84": [west, south, east, north],
        "assets": {
            "delta": f"assets/elevation-temporal/{geojson.name}",
            "delta_preview": f"assets/elevation-temporal/{preview.name}",
            "matched_segments": f"assets/elevation-temporal/{geojson.name}",
        },
        "preview": f"assets/elevation-temporal/{preview.name}",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, default=Path("build/icesat2-atl08"))
    parser.add_argument("--start-date", default="2018-10-14")
    parser.add_argument("--end-date", default=datetime.now(timezone.utc).date().isoformat())
    args = parser.parse_args()
    token = os.getenv("EARTHDATA_TOKEN", "").strip()
    if not token:
        raise RuntimeError("EARTHDATA_TOKEN is required for the NSIDC ATL08 download.")
    config = json.loads(Path("config/darvaza-aoi.json").read_text(encoding="utf-8"))
    bbox = [float(v) for v in config["bbox_wgs84"]]
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32640", always_xy=True)
    to_wgs84 = Transformer.from_crs("EPSG:32640", "EPSG:4326", always_xy=True)
    granules = search_granules(bbox, args.start_date, args.end_date)
    if not granules:
        raise RuntimeError("CMR returned no ATL08 v007 granules intersecting the Darvaza AOI.")

    failures, by_track = [], {}
    for row in granules:
        try:
            points = extract_points(download(row, args.cache_dir, token), row, bbox, to_utm)
            for key in {(p["rgt"], p["beam"]) for p in points}:
                selected = [p for p in points if (p["rgt"], p["beam"]) == key]
                year = utc(row["acquired_at"]).year
                by_track.setdefault(key, {}).setdefault(year, []).append({
                    "scene_id": row["id"], "acquired_at": row["acquired_at"], "points": selected,
                })
        except Exception as exc:
            failures.append({"granule": row["id"], "error": f"{type(exc).__name__}: {str(exc)[:240]}"})

    pairs = []
    for (rgt, beam), groups in sorted(by_track.items()):
        yearly = [(year, max(scenes, key=lambda x: len(x["points"]))) for year, scenes in sorted(groups.items())]
        for (year_a, first), (year_b, second) in zip(yearly, yearly[1:]):
            if year_a == year_b:
                continue
            matches = match_points(first["points"], second["points"])
            if len(matches) < MIN_MATCHED_SEGMENTS:
                continue
            pair = create_pair(f"icesat2_atl08_rgt{rgt}_{beam}_{year_a}_{year_b}",
                               first["points"], second["points"], matches, args.dataset_root, to_wgs84)
            pair.update({
                "before_scene_id": first["scene_id"], "after_scene_id": second["scene_id"],
                "before_date": first["acquired_at"][:10], "after_date": second["acquired_at"][:10],
                "before_acquired_at": first["acquired_at"], "after_acquired_at": second["acquired_at"],
            })
            pairs.append(pair)

    report = {
        "schema_version": "1.0.0", "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_id": "icesat-2-atl08", "product": "ATL08 v007",
        "aoi_bbox_wgs84": bbox, "cmr_granules_found": len(granules),
        "track_beams_with_data": len(by_track), "granule_failures": failures,
        "pair_count": len(pairs), "pairs": pairs,
        "quality_policy": {
            "minimum_terrain_photons": MIN_TERRAIN_PHOTONS,
            "maximum_height_uncertainty_m": MAX_UNCERTAINTY_M,
            "maximum_absolute_slope": MAX_ABS_SLOPE,
            "maximum_repeat_track_match_distance_m": MAX_MATCH_DISTANCE_M,
            "minimum_matched_segments": MIN_MATCHED_SEGMENTS,
        },
        "limitations": [
            "ATL08 terrain heights are sparse 100 m along-track estimates, not a continuous DEM.",
            "Only same-RGT, same-beam, spatially matched segments are compared; unmatched areas are not interpolated.",
            "Height differences are exploratory and can reflect instrument, geolocation, terrain-photon classification, or local surface changes.",
            "This product cannot establish crater-wide floor lowering or rim displacement.",
        ],
    }
    report_path = args.dataset_root / "geography/backups/darvaza/change/historical-elevation-pairs-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not pairs:
        raise RuntimeError(
            f"No eligible repeat-track ATL08 year pair passed QA "
            f"(CMR granules={len(granules)}, track/beam groups={len(by_track)})."
        )

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    manifest.setdefault("change_products", [])
    manifest.setdefault("before_after_pairs", [])
    manifest["change_products"] = [x for x in manifest["change_products"] if x.get("source_id") != "icesat-2-atl08"] + pairs
    manifest["before_after_pairs"] = [x for x in manifest["before_after_pairs"] if x.get("source_id") != "icesat-2-atl08"] + pairs
    manifest.setdefault("sources", [])
    source = next((x for x in manifest["sources"] if x.get("id") == "icesat-2-atl08"), None)
    if source is None:
        source = {
            "id": "icesat-2-atl08", "name": "ICESat-2 ATL08", "provider": "NASA NSIDC DAAC",
            "instrument": "ATLAS", "product_family": "ATL08 v007 terrain height",
            "sensing": "laser_altimetry", "has_thermal_band": False,
            "auth_method": "NASA Earthdata bearer token", "repository_url": "https://nsidc.org/data/atl08",
            "status": "healthy", "scene_count": 0, "native_resolution_m": 100,
        }
        manifest["sources"].append(source)
    source.update({
        "status": "healthy", "last_checked": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "last_successful_acquisition": max(x["after_acquired_at"] for x in pairs),
        "scene_count": len({scene for pair in pairs for scene in (pair["before_scene_id"], pair["after_scene_id"])}),
        "native_resolution_m": 100,
    })
    published_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    existing_observations = {row.get("id") for row in manifest.get("observations", [])}
    for pair in pairs:
        for side in ("before", "after"):
            scene_id = pair[f"{side}_scene_id"]
            observation_id = "icesat2-atl08-" + re.sub(r"[^A-Za-z0-9_.-]", "-", scene_id)
            if observation_id in existing_observations:
                continue
            manifest.setdefault("observations", []).append({
                "id": observation_id, "source_id": "icesat-2-atl08",
                "scene_id": scene_id, "acquired_at": pair[f"{side}_acquired_at"],
                "processed_at": published_at, "processing_version": "icesat2-atl08-repeat-track/1.0",
                "cloud_cover_pct": None, "valid_pixel_pct": None, "crs": "EPSG:4326",
                "resolution_m": 100,
                "quality_flags": ["terrain_photons>=5", "height_uncertainty<=2m",
                                  "same_RGT_same_beam_spatial_match"],
                "assets": [{
                    "id": pair["id"] + "-matched-segments",
                    "href": pair["assets"]["matched_segments"],
                    "title": "Matched ICESat-2 ATL08 terrain segments",
                    "media_type": "application/geo+json", "role": "change",
                }],
                "provenance": {
                    "pipeline_repository": "https://github.com/Emir731/Darvaza-Pipeline",
                    "commit_sha": os.getenv("GITHUB_SHA", ""),
                    "run_id": os.getenv("GITHUB_RUN_ID", ""),
                    "processing_version": "icesat2-atl08-repeat-track/1.0",
                    "input_scene_ids": [scene_id],
                    "software": ["Python", "h5py", "NumPy", "SciPy", "Matplotlib"],
                    "published_at": published_at,
                },
            })
            existing_observations.add(observation_id)
    args.manifest.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "source": "icesat-2-atl08", "granules_found": len(granules),
        "track_beam_groups": len(by_track), "published_year_pairs": len(pairs),
        "report": str(report_path),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
