"""Discover Darvaza-area satellite observations and emit the public manifest.

This stage performs catalogue discovery only. It deliberately does not claim that scenes
were downloaded, calibrated, co-registered, or analysed. Those stages remain pending until
a separately validated raster-processing implementation is added.

A commit containing [full-archive] triggers the configured historical backfill window
(up to 20,000 days) for supported optical, SAR, and Sentinel-2 candidate products.
The scheduled run repeats discovery so newly available scenes enter the rolling feed.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config" / "darvaza-aoi.json").read_text())
OUT = Path(os.getenv("MANIFEST_OUTPUT", "build/manifest.json"))
ASSET_ROOT = Path(os.getenv("ASSET_OUTPUT", "build/assets"))
DAYS_BACK = max(7, min(int(os.getenv("DAYS_BACK", "180")), 20000))
LIMIT = max(1, min(int(os.getenv("STAC_LIMIT", "100")), 500))
FIRMS_DAYS = max(1, min(int(os.getenv("FIRMS_DAYS", "10")), 30))
FIRMS_ARCHIVE_DAYS = max(5, min(int(os.getenv("FIRMS_ARCHIVE_DAYS", "90")), 90))
FIRMS_MAX_ARCHIVE_DAYS = max(5, min(int(os.getenv("FIRMS_MAX_ARCHIVE_DAYS", "90")), 90))
TIMEOUT = 45
NOW = datetime.now(timezone.utc)
START = NOW - timedelta(days=DAYS_BACK)
BBOX = CONFIG["bbox_wgs84"]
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
    for _ in range(100):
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


def thumbnail_asset(item: dict) -> list[dict]:
    assets = item.get("assets") or {}
    for key in ("thumbnail", "rendered_preview", "preview", "visual"):
        asset = assets.get(key)
        if not isinstance(asset, dict) or not asset.get("href"):
            continue
        media = str(asset.get("type") or "").lower()
        href = str(asset["href"])
        if media.startswith("image/") or href.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
            return [{
                "id": f"{item.get('id')}-{key}",
                "role": "thumbnail",
                "href": href,
                "media_type": media or "image/jpeg",
                "title": f"Catalogue thumbnail ({key})",
            }]
    return []


def observation_from_stac(item: dict, source_id: str, resolution: int) -> dict | None:
    props = item.get("properties") or {}
    acquired = iso(props.get("datetime") or props.get("start_datetime"))
    scene_id = str(item.get("id") or "")
    if not acquired or not scene_id:
        return None
    cloud = props.get("eo:cloud_cover")
    try:
        cloud = float(cloud) if cloud is not None else None
    except (TypeError, ValueError):
        cloud = None
    epsg = props.get("proj:epsg")
    crs = f"EPSG:{epsg}" if epsg else "EPSG:4326"
    observation = {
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
        "quality_flags": [{
            "code": "DISCOVERY_ONLY",
            "severity": "info",
            "message": "Catalogue metadata only; no local download, quality mask, or raster processing has been completed.",
        }],
        "assets": thumbnail_asset(item),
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

    # STAC Item geometry and bbox are WGS84 GeoJSON coordinates. Preserve them
    # so the public map can draw scene coverage instead of inventing locations.
    geometry = item.get("geometry")
    supported_geometry_types = {
        "Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"
    }
    if (
        isinstance(geometry, dict)
        and geometry.get("type") in supported_geometry_types
        and isinstance(geometry.get("coordinates"), list)
        and geometry["coordinates"]
    ):
        observation["geometry"] = geometry

    bbox = item.get("bbox")
    if isinstance(bbox, list) and len(bbox) in (4, 6):
        try:
            west, south, east, north = (float(value) for value in bbox[:4])
        except (TypeError, ValueError):
            pass
        else:
            if (
                all(math.isfinite(value) for value in (west, south, east, north))
                and -180 <= west <= 180 and -180 <= east <= 180
                and -90 <= south <= 90 and -90 <= north <= 90
                and west < east and south < north
            ):
                observation["bbox"] = [west, south, east, north]

    return observation


SOURCE_BASE = [
    {
        "id": "landsat-c2-l2", "name": "Landsat 4-9", "provider": "USGS / NASA",
        "instrument": "TM / ETM+ / OLI / TIRS", "product_family": "Collection 2 Level-2",
        "sensing": "optical_thermal", "has_thermal_band": True,
        "auth_method": "Public STAC catalogue; scene downloads may require provider access",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 30,
    },
    {
        "id": "sentinel-1-grd", "name": "Sentinel-1", "provider": "ESA / Copernicus",
        "instrument": "C-SAR", "product_family": "IW GRD (VV/VH)",
        "sensing": "sar", "has_thermal_band": False,
        "auth_method": "Copernicus Data Space STAC catalogue; product download may require OAuth2",
        "repository_url": None, "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 10,
    },
    {
        "id": "sentinel-1-rtc", "name": "Sentinel-1 RTC", "provider": "ESA / Microsoft Planetary Computer",
        "instrument": "C-SAR VV/VH", "product_family": "Radiometric Terrain Corrected backscatter COG",
        "sensing": "sar", "has_thermal_band": False,
        "auth_method": "Public Planetary Computer STAC with signed asset URLs",
        "repository_url": "https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc",
        "status": "not_connected", "last_checked": None,
        "last_successful_acquisition": None, "scene_count": None, "native_resolution_m": 10,
        "notes": "Upstream RTC product; local workflow clips and analyses VV/VH backscatter.",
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


def firms_query_windows(days: int, end_day=None) -> list[tuple[str, int]]:
    """Split a lookback window into FIRMS API requests of at most five days."""
    end_day = end_day or NOW.date()
    start_day = end_day - timedelta(days=max(1, days) - 1)
    return firms_query_windows_between(start_day, end_day)


def firms_query_windows_between(start_day, end_day) -> list[tuple[str, int]]:
    """Split an inclusive date range into provider-compliant five-day requests."""
    windows: list[tuple[str, int]] = []
    cursor = start_day
    while cursor <= end_day:
        span = min(5, (end_day - cursor).days + 1)
        windows.append((cursor.isoformat(), span))
        cursor += timedelta(days=span)
    return windows


def cap_firms_archive_start(start_day, end_day, max_days: int = FIRMS_MAX_ARCHIVE_DAYS):
    """Bound a single full-archive FIRMS pass to the API-safe 5-day-window budget."""
    if start_day > end_day:
        return start_day
    bounded_start = end_day - timedelta(days=max_days - 1)
    return max(start_day, bounded_start)


def firms_get(url: str, key: str):
    """Call FIRMS safely, waiting for the documented 10-minute quota reset if needed."""
    response = None
    for attempt in range(2):
        response = SESSION.get(url, timeout=TIMEOUT)
        if response.status_code < 400:
            return response
        detail = (response.text or "").replace(key, "[REDACTED]").strip()[:240]
        quota_error = "Exceeding allowed transaction limit" in detail or "Invalid MAP_KEY" in detail
        if attempt == 0 and quota_error:
            print("FIRMS MAP_KEY quota/temporary lock detected; waiting for the 10-minute transaction window to reset.")
            time.sleep(610)
            continue
        raise RuntimeError(f"FIRMS API HTTP {response.status_code}: {detail}")
    raise RuntimeError("FIRMS API request failed after quota-reset retry")


def firms_available_window(api_source: str, key: str):
    """Read NASA FIRMS archive coverage rather than assuming a fixed start date."""
    url = f"https://firms.modaps.eosdis.nasa.gov/api/data_availability/csv/{key}/{api_source}"
    response = firms_get(url, key)
    rows = list(csv.DictReader(io.StringIO(response.text)))
    row = next((item for item in rows if item.get("data_id") == api_source), None)
    if row is None:
        raise ValueError(f"FIRMS availability response omitted {api_source}")
    start_day = datetime.strptime(row["min_date"], "%Y-%m-%d").date()
    end_day = min(datetime.strptime(row["max_date"], "%Y-%m-%d").date(), NOW.date())
    start_day = cap_firms_archive_start(start_day, end_day)
    return firms_query_windows_between(start_day, end_day) if start_day <= end_day else []


def discover_firms(source_id: str, api_source: str, resolution: int, lookback_days: int | None = None, full_archive: bool = False) -> tuple[list[dict], str | None]:
    key = os.getenv("FIRMS_MAP_KEY", "").strip()
    if not key:
        return [], "FIRMS_MAP_KEY not configured"
    bbox = ",".join(str(x) for x in BBOX)
    rows: list[dict] = []
    fieldnames: list[str] | None = None
    windows = firms_available_window(api_source, key) if full_archive and api_source.endswith("_SP") else firms_query_windows(lookback_days or FIRMS_DAYS)
    for query_date, day_span in windows:
        url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/{api_source}/{bbox}/{day_span}/{query_date}"
        response = firms_get(url, key)
        reader = csv.DictReader(io.StringIO(response.text))
        if not reader.fieldnames or "acq_date" not in reader.fieldnames:
            raise ValueError("FIRMS response did not contain the expected detection CSV columns")
        if fieldnames is None:
            fieldnames = list(reader.fieldnames)
        elif fieldnames != list(reader.fieldnames):
            raise ValueError("FIRMS response schema changed between date windows")
        rows.extend(reader)
    if not fieldnames:
        raise ValueError("FIRMS returned no CSV header")
    by_date: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        date = row.get("acq_date")
        if date:
            by_date[date].append(row)
    observations = []
    for date, detections in sorted(by_date.items()):
        day = iso(date + "T00:00:00Z")
        if not day:
            continue
        relative = Path("assets") / "firms" / source_id / api_source / f"{date}.csv"
        path = OUT.parent / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        # Persist only the returned AOI CSV; the API key is never written to the output.
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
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


def classify_firms_source(successful_requests: int, failures: int, scene_count: int) -> tuple[str, str]:
    """Do not call an empty successful catalogue query healthy."""
    if successful_requests and scene_count > 0:
        return ("degraded", "partial") if failures else ("healthy", "success")
    if successful_requests:
        return "degraded", "partial"
    if failures:
        return "failing", "failed"
    return "not_connected", "skipped"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    ASSET_ROOT.mkdir(parents=True, exist_ok=True)
    sources = {x["id"]: dict(x) for x in SOURCE_BASE}
    observations: list[dict] = []
    runs: list[dict] = []
    errors: list[dict] = []

    jobs = [
        ("landsat-c2-l2", "https://planetarycomputer.microsoft.com/api/stac/v1", "landsat-c2-l2", 30, 80),
        ("sentinel-1-grd", "https://stac.dataspace.copernicus.eu/v1", "sentinel-1-grd", 10, None),
        ("sentinel-1-rtc", "https://planetarycomputer.microsoft.com/api/stac/v1", "sentinel-1-rtc", 10, None),
        ("sentinel-2-l2a", "https://stac.dataspace.copernicus.eu/v1", "sentinel-2-l2a", 10, 80),
    ]
    for source_id, endpoint, collection, resolution, cloud in jobs:
        started = datetime.now(timezone.utc)
        try:
            items = stac_search(endpoint, collection, cloud_max=cloud)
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

    # Suomi-NPP NRT stopped delivering new detections on 2026-11-02.
    # Keep it only in standard-processing archive queries; use active NRT
    # platforms for recent observations and SP products for the retrospective.
    firms_jobs = [
        ("viirs-375m", "VIIRS_NOAA20_NRT", 375, FIRMS_DAYS),
        ("viirs-375m", "VIIRS_NOAA21_NRT", 375, FIRMS_DAYS),
        ("modis-thermal", "MODIS_NRT", 1000, FIRMS_DAYS),
        ("viirs-375m", "VIIRS_SNPP_SP", 375, FIRMS_ARCHIVE_DAYS),
        ("viirs-375m", "VIIRS_NOAA20_SP", 375, FIRMS_ARCHIVE_DAYS),
        ("viirs-375m", "VIIRS_NOAA21_SP", 375, FIRMS_ARCHIVE_DAYS),
        ("modis-thermal", "MODIS_SP", 1000, FIRMS_ARCHIVE_DAYS),
    ]
    firms_success: dict[str, int] = {"viirs-375m": 0, "modis-thermal": 0}
    firms_found: dict[str, list[dict]] = {"viirs-375m": [], "modis-thermal": []}
    firms_errors: dict[str, list[str]] = {"viirs-375m": [], "modis-thermal": []}
    firms_started = datetime.now(timezone.utc)
    full_firms_archive = os.getenv("FIRMS_FULL_ARCHIVE", "false").strip().lower() == "true"
    for source_id, api_source, resolution, lookback_days in firms_jobs:
        try:
            found, skipped = discover_firms(source_id, api_source, resolution, lookback_days, full_archive=full_firms_archive)
            if skipped:
                print(f"SKIP FIRMS {api_source}: {skipped}")
                continue
            firms_success[source_id] += 1
            firms_found[source_id].extend(found)
            observations.extend(found)
            print(f"OK FIRMS {api_source}: {len(found)} detections grouped by acquisition date")
        except Exception as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if isinstance(exc, RuntimeError) and str(exc).startswith("FIRMS API HTTP"):
                detail = str(exc)[:240]  # firms_get redacts the MAP_KEY before raising
            else:
                detail = f"HTTP {status_code}" if status_code else type(exc).__name__
            firms_errors[source_id].append(detail)
            errors.append({"stage": "discovery", "message": f"FIRMS {api_source}: {detail}; request details withheld.", "scene_id": None})
            print(f"FAIL FIRMS {api_source}: {detail}")

    for source_id in ("viirs-375m", "modis-thermal"):
        subset = firms_found[source_id]
        successes = firms_success[source_id]
        failures = firms_errors[source_id]
        scene_count = len(subset)
        status, run_status = classify_firms_source(successes, len(failures), scene_count)
        stage = "discovery" if successes or failures else "credentials"
        sources[source_id].update({
            "status": status, "last_checked": iso(firms_started),
            "last_successful_acquisition": max((x["acquired_at"] for x in subset), default=None),
            "scene_count": scene_count,
        })
        runs.append({
            "id": f"{source_id}-firms-{firms_started.strftime('%Y%m%dT%H%M%SZ')}",
            "source_id": source_id, "started_at": iso(firms_started),
            "finished_at": iso(datetime.now(timezone.utc)), "status": run_status,
            "stage_reached": stage, "scenes_discovered": scene_count,
            "scenes_published": 0, "processing_version": "firms-discovery/0.2",
            "errors": [{"stage": "discovery", "message": x, "scene_id": None} for x in failures],
        })

    # Discovery success is not processing success: processed count remains zero.
    observations.sort(key=lambda x: x["acquired_at"], reverse=True)
    manifest = {
        "schema_version": "1.0.0", "generated_at": iso(datetime.now(timezone.utc)), "is_sample": False,
        "aoi": {
            "id": "darvaza-crater", "name": "Darvaza gas crater", "region": "Ahal",
            "country": "Turkmenistan",
            "center": {"lat": CONFIG["center"]["latitude"], "lon": CONFIG["center"]["longitude"]},
            "bbox": BBOX, "crs": "EPSG:4326",
        },
        "sources": list(sources.values()), "observations": observations,
        "before_after_pairs": [], "change_products": [], "pipeline_runs": runs,
        "time_series": {"thermal_activity": None, "crater_footprint": None, "surface_change": None},
    }
    OUT.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUT}: {len(observations)} observations; 0 processed scenes; 0 change products.")
    print("This run performs catalogue discovery and FIRMS hotspot retrieval only.")
    return 0 if any(s["status"] == "healthy" for s in sources.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
