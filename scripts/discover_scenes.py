"""Discover Darvaza-area satellite observations and emit the public manifest.

This module performs catalogue discovery and optional FIRMS point-detection retrieval.
Raster downloads and first-pass processing are handled by scripts/process_rasters.py.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from shapely.geometry import Point, shape

import requests
import planetary_computer

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config" / "darvaza-aoi.json").read_text())
OUT = Path(os.getenv("MANIFEST_OUTPUT", "build/manifest.json"))
ASSET_ROOT = Path(os.getenv("ASSET_OUTPUT", "build/assets"))
DAYS_BACK = max(7, min(int(os.getenv("DAYS_BACK", "180")), 730))
LIMIT = max(1, min(int(os.getenv("STAC_LIMIT", "100")), 500))
TIMEOUT = 45
NOW = datetime.now(timezone.utc)
START = NOW - timedelta(days=DAYS_BACK)
BBOX = CONFIG["bbox_wgs84"]
AOI_GEOMETRY = CONFIG.get("geometry")
AOI_SHAPE = shape(AOI_GEOMETRY) if AOI_GEOMETRY else None
WEST, SOUTH, EAST, NORTH = BBOX
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Darvaza-Watch-Pipeline/0.1 (+https://github.com/Emir731/Darvaza-Pipeline)", "Accept": "application/geo+json,application/json,text/csv,*/*"})


def iso(value: Any) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, TypeError):
        return None


def get_json(url: str, *, params: dict | None = None, body: dict | None = None) -> dict:
    response = SESSION.post(url, json=body, params=params, timeout=TIMEOUT) if body is not None else SESSION.get(url, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Catalogue response was not a JSON object")
    return payload


def stac_search(endpoint: str, collection: str, *, cloud_max: float | None = None) -> list[dict]:
    body: dict[str, Any] = {
        "collections": [collection],
        "bbox": BBOX,
        "datetime": f"{START.strftime('%Y-%m-%dT%H:%M:%SZ')}/{NOW.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "limit": LIMIT,
    }
    if cloud_max is not None:
        body["query"] = {"eo:cloud_cover": {"lte": cloud_max}}
    url = endpoint.rstrip("/") + "/search"
    items: list[dict] = []
    request_body: dict | None = body
    for _ in range(5):
        payload = get_json(url, body=request_body)
        features = payload.get("features", [])
        if isinstance(features, list):
            items.extend(x for x in features if isinstance(x, dict))
        next_link = next((x for x in payload.get("links", []) if x.get("rel") == "next"), None)
        if not next_link or not next_link.get("href"):
            break
        url = next_link["href"]
        if next_link.get("method", "GET").upper() == "POST":
            request_body = next_link.get("body") or {}
        else:
            request_body = None
    # Stable de-duplication by STAC item id.
    return list({str(x.get("id")): x for x in items if x.get("id")}.values())


def thumbnail_asset(item: dict, source_id: str) -> list[dict]:
    """Expose browse assets plus source raster assets needed by the processing stage."""
    assets = item.get("assets") or {}
    output: list[dict] = []
    for key in ("thumbnail", "rendered_preview", "preview", "visual"):
        asset = assets.get(key)
        if isinstance(asset, dict) and asset.get("href"):
            href = str(asset["href"])
            media = str(asset.get("type") or "").lower()
            if media.startswith("image/") or href.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
                output.append({"id": f"{item.get('id')}-{key}", "role": "thumbnail",
                    "href": href, "media_type": media or "image/jpeg",
                    "title": f"Catalogue thumbnail ({key})"})
                break
    # Keep only named scientific bands; never publish arbitrary ancillary assets.
    band_names = {
        "landsat-c2-l2": {"red", "green", "blue", "nir08", "swir16", "swir22", "qa_pixel", "qa_radsat", "lwir11", "ST_QA", "st_qa"},
        "sentinel-2-l2a": {"B02", "B03", "B04", "B08", "B11", "B12", "SCL", "AOT", "WVP"},
        "sentinel-1-rtc": {"VV", "VH", "vv", "vh"},
    }
    # STAC search responses may omit the collection field on individual items;
    # use the collection selected by the discovery job rather than relying on it.
    collection = source_id
    for key, asset in assets.items():
        if not isinstance(asset, dict) or not asset.get("href"):
            continue
        normalized = str(key).strip()
        allowed = band_names.get(collection, set())
        if normalized not in allowed:
            continue
        output.append({"id": f"{item.get('id')}-{normalized}", "role": "metadata",
            "href": str(asset["href"]), "media_type": str(asset.get("type") or "image/tiff"),
            "title": f"Source raster asset ({normalized})", "band": normalized})
    return output

def observation_from_stac(item: dict, source_id: str, resolution: int) -> dict | None:
    props = item.get("properties") or {}
    acquired = iso(props.get("datetime") or props.get("start_datetime"))
    scene_id = str(item.get("id") or "")
    if not acquired or not scene_id:
        return None
    # STAC bbox searches can return scenes that only overlap the rectangle.
    # Drop scenes whose actual footprint misses the user-drawn crater polygon.
    geometry = item.get("geometry")
    if AOI_SHAPE is not None and isinstance(geometry, dict):
        try:
            if not AOI_SHAPE.intersects(shape(geometry)):
                return None
        except Exception:
            pass
    if source_id == "landsat-c2-l2":
        parts = scene_id.split("_")
        tile = parts[2] if len(parts) > 2 else "unknown"
        comparison_group = "landsat-wrs-" + tile
    elif source_id == "sentinel-2-l2a":
        tile = next((part for part in scene_id.split("_") if len(part) == 6 and part.startswith("T")), None)
        comparison_group = "sentinel2-" + tile if tile else None
    else:
        relative = props.get("sat:relative_orbit")
        direction = props.get("sat:orbit_state")
        comparison_group = "sentinel1-" + str(relative) + "-" + str(direction) if relative is not None and direction else None
    cloud = props.get("eo:cloud_cover")
    try:
        cloud = float(cloud) if cloud is not None else None
    except (TypeError, ValueError):
        cloud = None
    epsg = props.get("proj:epsg")
    crs = f"EPSG:{epsg}" if epsg else "EPSG:4326"
    return {
        "id": f"{source_id}:{scene_id}",
        "source_id": source_id,
        "scene_id": scene_id,
        "acquired_at": acquired,
        "processed_at": None,
        "processing_version": "catalogue-discovery/0.1",
        "cloud_cover_pct": cloud,
        "valid_pixel_pct": None,
        "crs": crs,
        "resolution_m": resolution,
        "comparison_group": comparison_group,
        "quality_flags": [{
            "code": "DISCOVERY_ONLY",
            "severity": "info",
            "message": "Catalogue metadata only; no local download, quality mask, or raster processing has been completed.",
        }],
        "assets": thumbnail_asset(item, source_id),
        "provenance": {
            "pipeline_repository": "https://github.com/Emir731/Darvaza-Pipeline",
            "commit_sha": os.getenv("GITHUB_SHA"),
            "run_id": os.getenv("GITHUB_RUN_ID"),
            "processing_version": "catalogue-discovery/0.1",
            "input_scene_ids": [scene_id],
            "software": [{"name": "requests", "version": requests.__version__}],
            "published_at": None,
        },
    }


SOURCE_BASE = [
    {
        "id": "landsat-c2-l2", "name": "Landsat 8/9", "provider": "USGS / NASA",
        "instrument": "OLI / TIRS (OLI-2 / TIRS-2)", "product_family": "Collection 2 Level-2",
        "sensing": "optical_thermal", "has_thermal_band": True,
        "auth_method": "Microsoft Planetary Computer STAC; signed public COG assets",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 30,
    },
    {
        "id": "sentinel-1-rtc", "name": "Sentinel-1", "provider": "ESA / Copernicus",
        "instrument": "C-SAR", "product_family": "RTC backscatter (VV/VH)",
        "sensing": "sar", "has_thermal_band": False,
        "auth_method": "Microsoft Planetary Computer STAC; signed public COG assets",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 10,
    },
    {
        "id": "sentinel-2-l2a", "name": "Sentinel-2", "provider": "ESA / Copernicus",
        "instrument": "MSI", "product_family": "Level-2A surface reflectance",
        "sensing": "optical", "has_thermal_band": False,
        "auth_method": "Copernicus Data Space STAC catalogue; product download may require OAuth2",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 10,
    },
    {
        "id": "viirs-375m", "name": "VIIRS", "provider": "NASA / NOAA",
        "instrument": "VIIRS (Suomi NPP, NOAA-20, NOAA-21)", "product_family": "FIRMS active-fire detections",
        "sensing": "thermal", "has_thermal_band": True,
        "auth_method": "NASA FIRMS MAP_KEY (optional hotspot feed)",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 375,
        "notes": "FIRMS hotspot detections are not a thermal raster or a crater-temperature measurement.",
    },
    {
        "id": "modis-thermal", "name": "MODIS", "provider": "NASA",
        "instrument": "MODIS (Terra, Aqua)", "product_family": "FIRMS active-fire detections",
        "sensing": "thermal", "has_thermal_band": True,
        "auth_method": "NASA FIRMS MAP_KEY (optional hotspot feed)",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 1000,
        "notes": "FIRMS hotspot detections are not a thermal raster or a crater-temperature measurement.",
    },
]


def discover_firms(source_id: str, api_source: str, resolution: int) -> tuple[list[dict], str | None]:
    key = os.getenv("FIRMS_MAP_KEY", "").strip()
    if not key:
        return [], "FIRMS_MAP_KEY not configured"
    bbox = ",".join(str(x) for x in BBOX)
    url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{api_source}/{bbox}/5"
    response = SESSION.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.text))
    rows = list(reader)
    if not reader.fieldnames or "acq_date" not in reader.fieldnames:
        raise ValueError("FIRMS response did not contain the expected detection CSV columns")
    by_date: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        try:
            if AOI_SHAPE is not None and not AOI_SHAPE.covers(Point(float(row["longitude"]), float(row["latitude"]))):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        date = row.get("acq_date")
        if date:
            by_date[date].append(row)
    observations = []
    for date, detections in sorted(by_date.items()):
        day = iso(date + "T00:00:00Z")
        if not day:
            continue
        relative = Path("assets") / "firms" / source_id / f"{date}.csv"
        path = ASSET_ROOT.parent / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        # Persist only the returned AOI CSV; the API key is never written to the output.
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=reader.fieldnames)
            writer.writeheader()
            writer.writerows(detections)
        scene_id = f"{api_source}-{date}"
        observations.append({
            "id": f"{source_id}:{scene_id}", "source_id": source_id, "scene_id": scene_id,
            "acquired_at": day, "processed_at": None, "processing_version": "firms-discovery/0.1",
            "cloud_cover_pct": None, "valid_pixel_pct": None, "crs": "EPSG:4326",
            "resolution_m": resolution,
            "quality_flags": [{
                "code": "HOTSPOT_DETECTIONS_NOT_RASTER",
                "severity": "warning",
                "message": "FIRMS point detections only; this is not a calibrated thermal image or crater-temperature estimate.",
            }],
            "assets": [{
                "id": scene_id + "-csv", "role": "metadata",
                "href": relative.as_posix(), "media_type": "text/csv",
                "title": f"FIRMS detections for {date}",
            }],
            "provenance": {
                "pipeline_repository": "https://github.com/Emir731/Darvaza-Pipeline",
                "commit_sha": os.getenv("GITHUB_SHA"), "run_id": os.getenv("GITHUB_RUN_ID"),
                "processing_version": "firms-discovery/0.1", "input_scene_ids": [scene_id],
                "software": [{"name": "requests", "version": requests.__version__}],
                "published_at": None,
            },
        })
    return observations, None


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ASSET_ROOT.mkdir(parents=True, exist_ok=True)
    sources = {x["id"]: dict(x) for x in SOURCE_BASE}
    observations: list[dict] = []
    runs: list[dict] = []
    errors: list[dict] = []

    jobs = [
        ("landsat-c2-l2", "https://planetarycomputer.microsoft.com/api/stac/v1", "landsat-c2-l2", 30, 80),
        ("sentinel-1-rtc", "https://planetarycomputer.microsoft.com/api/stac/v1", "sentinel-1-rtc", 10, None),
        ("sentinel-2-l2a", "https://planetarycomputer.microsoft.com/api/stac/v1", "sentinel-2-l2a", 10, 80),
    ]
    for source_id, endpoint, collection, resolution, cloud in jobs:
        started = datetime.now(timezone.utc)
        try:
            items = stac_search(endpoint, collection, cloud_max=cloud)
            # Planetary Computer COG assets use short-lived SAS URLs.
            # Sign every collection (Landsat, Sentinel-1 RTC, Sentinel-2 L2A)
            # before persisting asset hrefs into the manifest.
            items = [planetary_computer.sign(i) for i in items]
            found = [x for x in (observation_from_stac(i, source_id, resolution) for i in items) if x]
            observations.extend(found)
            source = sources[source_id]
            source.update({
                "status": "healthy", "last_checked": iso(started),
                "last_successful_acquisition": max((x["acquired_at"] for x in found), default=None),
                "scene_count": len(found),
            })
            runs.append({
                "id": f"{source_id}-{started.strftime('%Y%m%dT%H%M%SZ')}",
                "source_id": source_id, "started_at": iso(started), "finished_at": iso(datetime.now(timezone.utc)),
                "status": "success", "stage_reached": "discovery",
                "scenes_discovered": len(found), "scenes_published": 0,
                "processing_version": "catalogue-discovery/0.1", "errors": [],
            })
            print(f"OK {source_id}: {len(found)} catalogue items")
        except Exception as exc:
            sources[source_id].update({"status": "failing", "last_checked": iso(started)})
            errors.append({"stage": "discovery", "message": f"{source_id}: {type(exc).__name__}: {str(exc)[:240]}", "scene_id": None})
            runs.append({
                "id": f"{source_id}-{started.strftime('%Y%m%dT%H%M%SZ')}",
                "source_id": source_id, "started_at": iso(started), "finished_at": iso(datetime.now(timezone.utc)),
                "status": "failed", "stage_reached": "discovery",
                "scenes_discovered": 0, "scenes_published": 0,
                "processing_version": "catalogue-discovery/0.1",
                "errors": [{"stage": "discovery", "message": f"{type(exc).__name__}: {str(exc)[:240]}", "scene_id": None}],
            })
            print(f"FAIL {source_id}: {type(exc).__name__}")

    firms_jobs = [
        ("viirs-375m", "VIIRS_SNPP_NRT", 375),
        ("viirs-375m", "VIIRS_NOAA20_NRT", 375),
        ("viirs-375m", "VIIRS_NOAA21_NRT", 375),
        ("modis-thermal", "MODIS_NRT", 1000),
    ]
    firms_success_sources = set()
    firms_failed_sources = set()
    firms_feed_results = {}
    firms_started = datetime.now(timezone.utc)
    for source_id, api_source, resolution in firms_jobs:
        try:
            found, skipped = discover_firms(source_id, api_source, resolution)
            if skipped:
                firms_feed_results[api_source] = {"status": "not_configured", "detections": None}
                print(f"SKIP FIRMS {api_source}: {skipped}")
                continue
            observations.extend(found)
            firms_success_sources.add(source_id)
            firms_feed_results[api_source] = {"status": "checked", "detections": len(found)}
            print(f"OK FIRMS {api_source}: {len(found)} detections")
        except Exception as exc:
            # Never persist request exception text: HTTP errors may include the credential-bearing URL.
            firms_failed_sources.add(source_id)
            firms_feed_results[api_source] = {"status": "failed", "detections": None}
            errors.append({"stage": "discovery", "message": f"FIRMS {api_source}: {type(exc).__name__}; request details withheld.", "scene_id": None})
            print(f"FAIL FIRMS {api_source}: {type(exc).__name__}")
    for source_id in ("viirs-375m", "modis-thermal"):
        subset = [x for x in observations if x["source_id"] == source_id and x["processing_version"] == "firms-discovery/0.1"]
        if source_id in firms_success_sources:
            if source_id in firms_failed_sources:
                source_status, run_status = "degraded", "partial"
            else:
                source_status = "healthy" if subset else "no_detections"
                run_status = "success" if subset else "empty"
        elif not os.getenv("FIRMS_MAP_KEY", "").strip():
            source_status, run_status = "not_configured", "skipped"
            print(f"SKIP FIRMS {source_id}: FIRMS_MAP_KEY not configured")
        else:
            source_status, run_status = "failing", "failed"
        sources[source_id].update({
            "status": source_status, "last_checked": iso(NOW),
            "last_successful_acquisition": max((x["acquired_at"] for x in subset), default=None),
            "scene_count": len(subset),
        })
        runs.append({
            "id": f"{source_id}-firms-{firms_started.strftime('%Y%m%dT%H%M%SZ')}",
            "source_id": source_id, "started_at": iso(firms_started),
            "finished_at": iso(datetime.now(timezone.utc)), "status": run_status,
            "stage_reached": "discovery", "scenes_discovered": len(subset),
            "scenes_published": 0, "processing_version": "firms-discovery/0.1",
            "errors": [],
        })

    # Explicit daily zero/non-zero counts distinguish "checked, no detections"
    # from a feed that was not checked or was unavailable.
    checked_dates = [(NOW.date() - timedelta(days=offset)).isoformat() for offset in reversed(range(5))]
    for source_id, api_source, _resolution in firms_jobs:
        result = firms_feed_results.get(api_source, {"status": "not_configured", "detections": None})
        if result["status"] == "checked":
            result["daily"] = []
            for date in checked_dates:
                count = sum(1 for obs in observations
                            if obs["source_id"] == source_id
                            and obs["scene_id"].startswith(api_source + "-")
                            and obs["acquired_at"].startswith(date))
                result["daily"].append({"date": date, "detections": count})
        result["source_id"] = source_id
        firms_feed_results[api_source] = result

    # Discovery success is not processing success: processed count remains zero.
    observations.sort(key=lambda x: x["acquired_at"], reverse=True)
    manifest = {
        "schema_version": "1.0.0", "generated_at": iso(datetime.now(timezone.utc)), "is_sample": False,
        "aoi": {
            "id": "darvaza-crater", "name": "Darvaza gas crater", "region": "Ahal",
            "country": "Turkmenistan",
            "center": {"lat": CONFIG["center"]["latitude"], "lon": CONFIG["center"]["longitude"]},
            "bbox": BBOX, "geometry": AOI_GEOMETRY, "crs": "EPSG:4326",
        },
        "sources": list(sources.values()), "observations": observations,
        "fire_detection_summary": {
            "checked_at": iso(NOW), "lookback_days": 5,
            "feeds": firms_feed_results
        },
        "before_after_pairs": [], "change_products": [], "pipeline_runs": runs,
        "time_series": {"thermal_activity": None, "crater_footprint": None, "surface_change": None},
    }
    OUT.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUT}: {len(observations)} observations; 0 processed scenes; 0 change products.")
    print("This run performs catalogue discovery and FIRMS hotspot retrieval only.")
    return 0 if any(s["status"] == "healthy" for s in sources.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
