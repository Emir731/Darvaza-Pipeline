#!/usr/bin/env python3
"""Validate the public 12-module Turkmenistan geography catalogue."""
from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

EXPECTED_IDS = {
    "topography", "desertification", "rivers", "water", "land-cover", "geology",
    "elevation-3d", "caspian-coast", "climate", "change-detection", "temperature", "darvaza",
}
ALLOWED_STATUS = {"planned", "partial", "available"}


def validate(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0.0":
        raise ValueError("schema_version must be 1.0.0")
    modules = data.get("modules")
    if not isinstance(modules, list):
        raise ValueError("modules must be an array")
    ids = [item.get("id") for item in modules]
    if len(ids) != len(set(ids)):
        raise ValueError("module IDs must be unique")
    if set(ids) != EXPECTED_IDS:
        raise ValueError(f"module IDs differ from required 12 modules: {sorted(set(ids) ^ EXPECTED_IDS)}")
    for item in modules:
        if not item.get("display_note"):
            raise ValueError(f"{item.get('id')} is missing a method/limitations display_note")
        if item.get("status") not in ALLOWED_STATUS:
            raise ValueError(f"invalid status for {item.get('id')}")
        for field in ("name", "summary", "datasets"):
            if not item.get(field):
                raise ValueError(f"{item.get('id')} is missing {field}")
        if item.get("url") and urlparse(item["url"]).scheme != "https":
            raise ValueError(f"{item.get('id')} map service URL must use HTTPS")
        if item.get("boundary_asset_path"):
            boundary_asset = PurePosixPath(item["boundary_asset_path"])
            if boundary_asset.is_absolute() or ".." in boundary_asset.parts or not item["boundary_asset_path"].startswith("geography/assets/"):
                raise ValueError(f"{item.get('id')} has an unsafe boundary asset path")
            boundary_file = path.parent.parent / Path(*boundary_asset.parts)
            if not boundary_file.is_file():
                raise ValueError(f"{item.get('id')} references a missing boundary asset: {item['boundary_asset_path']}")
        if item.get("analysis_asset_path"):
            analysis_asset = PurePosixPath(item["analysis_asset_path"])
            if analysis_asset.is_absolute() or ".." in analysis_asset.parts or not item["analysis_asset_path"].startswith("geography/assets/"):
                raise ValueError(f"{item.get('id')} has an unsafe analysis asset path")
            analysis_file = path.parent.parent / Path(*analysis_asset.parts)
            if not analysis_file.is_file():
                raise ValueError(f"{item.get('id')} references a missing analysis asset: {item['analysis_asset_path']}")
        if item.get("asset_path"):
            asset = PurePosixPath(item["asset_path"])
            if asset.is_absolute() or ".." in asset.parts or not item["asset_path"].startswith("geography/assets/"):
                raise ValueError(f"{item.get('id')} has an unsafe geography asset path")
            asset_file = path.parent.parent / Path(*asset.parts)
            if not asset_file.is_file():
                raise ValueError(f"{item.get('id')} references a missing published asset: {item['asset_path']}")
        if item.get("type") == "geojson" and not (item.get("asset_path") or item.get("url")):
            raise ValueError(f"{item.get('id')} GeoJSON layer must declare an asset_path or HTTPS URL")
        if item.get("type") and item["type"] not in {"tile", "wms", "geojson"}:
            raise ValueError(f"{item.get('id')} has unsupported map layer type")
        if item.get("type") == "wms" and not item.get("layers"):
            raise ValueError(f"{item.get('id')} WMS layer name is required")
        for dataset in item["datasets"]:
            for field in ("name", "provider", "resolution", "temporal_coverage", "url", "license", "limitations"):
                if not dataset.get(field):
                    raise ValueError(f"{item.get('id')} dataset missing {field}")
            if urlparse(dataset["url"]).scheme != "https":
                raise ValueError(f"{item.get('id')} dataset URL must use HTTPS")
    elevation = next(item for item in modules if item.get("id") == "elevation-3d")
    elevation_note = elevation.get("display_note", "")
    for phrase in ("1,296 elevation points", "36 × 36 grid", "24–37 km apart", "not a 90 m-resolution surface"):
        if phrase not in elevation_note:
            raise ValueError(f"elevation-3d display_note must include current mesh provenance: {phrase}")
    if "100-point" in elevation_note or "100 coordinate points" in elevation_note:
        raise ValueError("elevation-3d display_note contains stale 100-point sampling metadata")

    topography = next(item for item in modules if item.get("id") == "topography")
    hillshade = topography["datasets"][0]
    if hillshade.get("name") != "Esri World Hillshade" or hillshade.get("provider") != "Esri":
        raise ValueError("topography must identify the actual Esri World Hillshade layer source")
    if "World_Hillshade/MapServer" not in hillshade.get("url", ""):
        raise ValueError("topography dataset URL must identify the live Esri World Hillshade service")
    topography_note = topography.get("display_note", "")
    for phrase in ("not a numeric DEM", "Copernicus DEM GLO-30 raster processing is not integrated", "coarse sampled slope summary is not a 90 m slope map"):
        if phrase not in topography_note:
            raise ValueError(f"topography display_note must distinguish live hillshade from DEM/slope products: {phrase}")

    climate = next(item for item in modules if item.get("id") == "climate")
    climate_note = climate.get("display_note", "")
    for phrase in ("five cities", "Ashgabat", "Turkmenbashi", "Dashoguz", "Mary", "Turkmenabat", "1991–2020 reference climatology", "not official station normals", "at least 20 qualifying years", "complete daily precipitation totals"):
        if phrase not in climate_note:
            raise ValueError(f"climate display_note must document five-city coverage: {phrase}")
    return data


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("geography/catalog.json")
    data = validate(path)
    print(f"PASS: {len(data['modules'])} modules; provenance and limitations present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
