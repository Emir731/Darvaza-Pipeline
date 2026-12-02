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
from shapely.geometry import shape, mapping
from shapely.validation import make_valid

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


def fetch_country_boundary(session: requests.Session):
    """Fetch the open Turkmenistan ADM0 boundary used to clip the rectangular OSM query."""
    metadata_url = "https://www.geoboundaries.org/api/current/gbOpen/TKM/ADM0/"
    response = session.get(metadata_url, timeout=(20, 60))
    response.raise_for_status()
    metadata = response.json()
    boundary_url = metadata.get("simplifiedGeometryGeoJSON") or metadata.get("gjDownloadURL")
    if not boundary_url:
        raise RuntimeError("geoBoundaries returned no downloadable Turkmenistan ADM0 geometry")
    boundary_response = session.get(boundary_url, timeout=(20, 120))
    boundary_response.raise_for_status()
    boundary_data = boundary_response.json()
    if boundary_data.get("type") == "FeatureCollection":
        geometries = [shape(item["geometry"]) for item in boundary_data.get("features", []) if item.get("geometry")]
        if not geometries:
            raise RuntimeError("Turkmenistan ADM0 GeoJSON contains no geometry")
        from shapely.ops import unary_union
        boundary = unary_union(geometries)
    elif boundary_data.get("type") == "Feature":
        boundary = shape(boundary_data["geometry"])
    else:
        boundary = shape(boundary_data)
    boundary = make_valid(boundary)
    if boundary.is_empty or boundary.geom_type not in ("Polygon", "MultiPolygon"):
        raise RuntimeError("geoBoundaries ADM0 geometry is empty or not polygonal")
    return boundary, {
        "provider": "geoBoundaries",
        "source_url": boundary_url,
        "metadata_url": metadata_url,
        "boundary_id": metadata.get("boundaryID"),
        "boundary_year": metadata.get("boundaryYearRepresented") or metadata.get("boundaryYear"),
        "license": metadata.get("boundaryLicense"),
        "attribution": "geoBoundaries · Turkmenistan ADM0",
    }


def clip_feature(feature: dict, boundary) -> list[dict]:
    """Clip a mapped water feature to the national polygon, preserving split parts."""
    source_geometry = shape(feature["geometry"])
    if not source_geometry.is_valid:
        source_geometry = make_valid(source_geometry)
    clipped = source_geometry.intersection(boundary)
    if clipped.is_empty:
        return []
    parts = list(clipped.geoms) if clipped.geom_type == "GeometryCollection" else [clipped]
    output = []
    for index, part in enumerate(parts):
        if part.is_empty or part.geom_type not in ("LineString", "MultiLineString", "Polygon", "MultiPolygon"):
            continue
        item = {
            "type": "Feature",
            "id": feature["id"] if len(parts) == 1 else f"{feature['id']}#part-{index + 1}",
            "properties": dict(feature["properties"]),
            "geometry": mapping(part),
        }
        output.append(item)
    return output


def make_boundary_feature(boundary, metadata: dict) -> dict:
    """Serialize the exact geoBoundaries ADM0 geometry used for clipping."""
    return {
        "type": "Feature",
        "properties": {
            **metadata,
            "source": "geoBoundaries open ADM0",
            "boundary_view": "administrative reference",
            "limitations": "Generalised administrative reference boundary; not legal, cadastral or survey-grade.",
        },
        "geometry": mapping(boundary),
    }


def fetch() -> dict:
    session = requests.Session()
    session.headers.update({"User-Agent": "DarvazaWatch/1.0 (open geography research)"})
    errors = []
    boundary, boundary_metadata = fetch_country_boundary(session)
    boundary_feature = make_boundary_feature(boundary, boundary_metadata)
    for attempt in range(6):
        endpoint = OVERPASS_ENDPOINTS[attempt % len(OVERPASS_ENDPOINTS)]
        try:
            response = session.post(endpoint, data={"data": QUERY}, timeout=(20, 240))
            response.raise_for_status()
            payload = response.json()
            elements = payload.get("elements", [])
            source_features = [feature for item in elements if (feature := to_feature(item))]
            features = [clipped for feature in source_features for clipped in clip_feature(feature, boundary)]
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
                    "query_bbox_wsen": [WEST, SOUTH, EAST, NORTH],
                    "boundary": boundary_metadata,
                    "feature_count": len(features),
                    "source_feature_count_before_clipping": len(source_features),
                    "clipping": "All OSM features are intersected with the geoBoundaries Turkmenistan ADM0 polygon; neighboring-country features are excluded.",
                    "limitations": (
                        "Community-mapped features only. Completeness, names, geometry and "
                        "seasonal/intermittent status vary; absence is not evidence that a "
                        "waterway or water body does not exist. Not a flow or water-volume model."
                    ),
                    "overpass_endpoint": endpoint,
                },
                "features": features,
                "boundary_feature": boundary_feature,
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
    boundary_feature = data.pop("boundary_feature")
    target = args.output / "turkmenistan-waterways.geojson"
    temporary = target.with_suffix(".geojson.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(target)
    print(f"Published candidate: {target} ({data['metadata']['feature_count']} features)")
    boundary_target = args.output / "turkmenistan-adm0.geojson"
    boundary_temporary = boundary_target.with_suffix(".geojson.tmp")
    boundary_temporary.write_text(json.dumps(boundary_feature, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    boundary_temporary.replace(boundary_target)
    print(f"Published country boundary: {boundary_target} ({boundary_feature['properties']['provider']})")
    print(f"Bytes: {target.stat().st_size}")
    print("Attribution: © OpenStreetMap contributors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
