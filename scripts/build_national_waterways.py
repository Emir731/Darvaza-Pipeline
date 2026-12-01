#!/usr/bin/env python3
"""Build a reproducible Turkmenistan OSM waterways GeoJSON extract.

This is a mapped-feature inventory, not a hydrological survey. OSM completeness
and positional accuracy vary by region; source and extraction time are retained.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

SOUTH, WEST, NORTH, EAST = 35.0, 52.0, 43.0, 67.5
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
QUERY = f"""[out:json][timeout:180][maxsize:536870912];
(
  way["waterway"~"^(river|canal|stream|ditch|drain|riverbank)$"]({SOUTH},{WEST},{NORTH},{EAST});
  way["natural"="water"]({SOUTH},{WEST},{NORTH},{EAST});
  way["landuse"="reservoir"]({SOUTH},{WEST},{NORTH},{EAST});
);
out geom;
"""


def to_feature(element: dict) -> dict | None:
    geometry = element.get("geometry") or []
    if len(geometry) < 2:
        return None
    coordinates = [[point["lon"], point["lat"]] for point in geometry]
    tags = element.get("tags") or {}
    is_area = (
        len(coordinates) >= 4
        and coordinates[0] == coordinates[-1]
        and (
            tags.get("natural") == "water"
            or tags.get("landuse") == "reservoir"
            or tags.get("waterway") == "riverbank"
        )
    )
    geom = {"type": "Polygon", "coordinates": [coordinates]} if is_area else {
        "type": "LineString", "coordinates": coordinates
    }
    props = {
        "osm_type": "way",
        "osm_id": element.get("id"),
        "name": tags.get("name"),
        "name_en": tags.get("name:en"),
        "waterway": tags.get("waterway"),
        "natural": tags.get("natural"),
        "water": tags.get("water"),
        "landuse": tags.get("landuse"),
        "intermittent": tags.get("intermittent"),
        "seasonal": tags.get("seasonal"),
        "source": "OpenStreetMap contributors",
        "license": "ODbL",
    }
    return {"type": "Feature", "id": f"way/{element.get('id')}", "properties": props, "geometry": geom}


def fetch() -> dict:
    session = requests.Session()
    session.headers.update({"User-Agent": "DarvazaWatch/1.0 (open geography research)"})
    errors = []
    for attempt in range(6):
        endpoint = OVERPASS_ENDPOINTS[attempt % len(OVERPASS_ENDPOINTS)]
        try:
            response = session.post(endpoint, data={"data": QUERY}, timeout=(20, 240))
            response.raise_for_status()
            payload = response.json()
            elements = payload.get("elements", [])
            features = [feature for item in elements if (feature := to_feature(item))]
            if not features:
                raise RuntimeError("Overpass returned no usable water features")
            return {
                "type": "FeatureCollection",
                "name": "Turkmenistan mapped waterways and water bodies",
                "metadata": {
                    "source": "OpenStreetMap contributors",
                    "license": "Open Database License (ODbL)",
                    "attribution": "© OpenStreetMap contributors",
                    "retrieved_at": datetime.now(timezone.utc).isoformat(),
                    "bbox_wsen": [WEST, SOUTH, EAST, NORTH],
                    "feature_count": len(features),
                    "limitations": (
                        "Community-mapped features only. Completeness, names, geometry and "
                        "seasonal/intermittent status vary; absence is not evidence that a "
                        "waterway or water body does not exist. Not a flow or water-volume model."
                    ),
                    "overpass_endpoint": endpoint,
                },
                "features": features,
            }
        except Exception as exc:
            errors.append(f"{endpoint}: {type(exc).__name__}: {exc}")
            print(f"Overpass attempt {attempt + 1}/6 failed: {errors[-1]}", flush=True)
            if attempt < 5:
                time.sleep(min(2 ** attempt, 30))
    raise RuntimeError("All six Overpass attempts failed:\n" + "\n".join(errors))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("geography/assets"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    data = fetch()
    target = args.output / "turkmenistan-waterways.geojson"
    temporary = target.with_suffix(".geojson.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(target)
    print(f"Published candidate: {target} ({data['metadata']['feature_count']} features)")
    print(f"Bytes: {target.stat().st_size}")
    print("Attribution: © OpenStreetMap contributors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
