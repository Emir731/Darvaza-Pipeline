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


def validate_modis_samples(path: Path) -> dict:
    """Validate the published MOD13Q1 sample asset against its documented method."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0.0" or data.get("product") != "MOD13Q1":
        raise ValueError("MODIS vegetation asset must use schema 1.0.0 and product MOD13Q1")
    if data.get("status") == "unavailable":
        if data.get("sites") != [] or not data.get("error") or not isinstance(data.get("limitations"), list) or not data.get("limitations"):
            raise ValueError("Unavailable MODIS reference must have empty sites, an explicit error, and documented limitations")
        return data
    if data.get("period") != "2016-2025":
        raise ValueError("MODIS vegetation asset must cover 2016-2025")
    if "4 km × 4 km" not in data.get("sampling_method", ""):
        raise ValueError("MODIS sampling_method must document the 4 km × 4 km city window")
    expected_sites = {"Ashgabat", "Turkmenbashi", "Dashoguz", "Mary", "Turkmenabat"}
    sites = data.get("sites")
    if not isinstance(sites, list) or {site.get("name") for site in sites} != expected_sites or len(sites) != 5:
        raise ValueError("MODIS vegetation asset must contain exactly the five documented city sites")
    quality_phrase = "MODLAND QA bits 0–1 = 00 (good); VI usefulness bits 2–5 = 0 or 1"
    for site in sites:
        if site.get("window_km_above_below") != 2 or site.get("window_km_left_right") != 2:
            raise ValueError(f"{site.get('name')} MODIS window must be 2 km in each direction (4 km × 4 km total)")
        samples = site.get("samples")
        if not isinstance(samples, list) or not 8 <= len(samples) <= 10:
            raise ValueError(f"{site.get('name')} must contain 8–10 season-matched annual samples from 2016–2025")
        years = [sample.get("year") for sample in samples]
        if len(set(years)) != len(years) or not set(years).issubset(set(range(2016, 2026))):
            raise ValueError(f"{site.get('name')} MODIS samples must contain unique years within 2016–2025")
        valid_years = 0
        for sample in samples:
            if quality_phrase not in sample.get("quality_rule", ""):
                raise ValueError(f"{site.get('name')} sample is missing the exact MODIS QA method")
            valid = sample.get("valid_pixel_count")
            good = sample.get("good_qa_pixel_count")
            total = sample.get("total_pixel_count")
            if not all(isinstance(value, int) and value >= 0 for value in (valid, good, total)):
                raise ValueError(f"{site.get('name')} sample pixel counts must be non-negative integers")
            if not valid <= good <= total:
                raise ValueError(f"{site.get('name')} sample pixel counts violate valid ≤ good QA ≤ total")
            if valid > 0:
                valid_years += 1
                mean = sample.get("mean_ndvi")
                median = sample.get("median_ndvi")
                if not isinstance(mean, (int, float)) or not -0.2 <= mean <= 1:
                    raise ValueError(f"{site.get('name')} sample mean NDVI must be within the MOD13Q1 valid scaled range -0.2–1.0")
                if not isinstance(median, (int, float)) or not -0.2 <= median <= 1:
                    raise ValueError(f"{site.get('name')} sample median NDVI must be within the MOD13Q1 valid scaled range -0.2–1.0")
            elif sample.get("mean_ndvi") is not None or sample.get("median_ndvi") is not None:
                raise ValueError(f"{site.get('name')} missing-quality sample must not contain an interpolated NDVI value")
        if site.get("valid_year_count") != valid_years:
            raise ValueError(f"{site.get('name')} valid_year_count does not match its samples")
        if valid_years < 8:
            raise ValueError(f"{site.get('name')} has only {valid_years}/10 quality-approved MODIS years; minimum is 8")
    return data


# The central Darvaza-Data catalogue and source registry are checked as one versioned contract.
def validate(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    publication = data.get("latest_publication")
    if publication is not None:
        required_publication_fields = {
            "published_at", "dataset", "dataset_revision", "pipeline_run_id",
            "pipeline_commit", "module_reports", "scientific_status_note",
        }
        missing_publication_fields = required_publication_fields - set(publication)
        if missing_publication_fields:
            raise ValueError(
                "latest_publication is missing provenance fields: "
                + ", ".join(sorted(missing_publication_fields))
            )
        if publication.get("dataset") != "drake31/darvaza-watch-data":
            raise ValueError("latest_publication points to an unexpected dataset")
        if not str(publication.get("published_at", "")).startswith("2026-"):
            raise ValueError("latest_publication must include a dated UTC publication timestamp")
        if not isinstance(publication.get("pipeline_run_id"), int):
            raise ValueError("latest_publication pipeline_run_id must be an integer")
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
    strategy_policy = data.get("source_strategy_policy")
    if strategy_policy is not None:
        registry_path = path.parent / "source-registry.json"
        if not registry_path.is_file():
            raise ValueError("catalogue declares source_strategy_policy but geography/source-registry.json is missing")
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        if registry.get("schema_version") != "1.0.0":
            raise ValueError("source registry schema_version must be 1.0.0")
        registry_modules = registry.get("modules", [])
        registry_by_id = {item.get("id"): item for item in registry_modules}
        if set(registry_by_id) != EXPECTED_IDS or len(registry_modules) != len(EXPECTED_IDS):
            raise ValueError("source registry must contain exactly the 12 public geography modules")
        for item in modules:
            strategy = item.get("source_strategy")
            source_record = registry_by_id.get(item["id"])
            if not isinstance(strategy, dict) or not source_record:
                raise ValueError(f"{item['id']} is missing its source strategy")
            if strategy.get("measurement_group") != source_record.get("measurement_group"):
                raise ValueError(f"{item['id']} measurement group does not match the source registry")
            if strategy.get("primary", {}).get("id") != source_record.get("primary", {}).get("id"):
                raise ValueError(f"{item['id']} primary source does not match the source registry")
# Compare ordered IDs, not names: the registry is the canonical source contract.
            expected_backups = [source.get("id") for source in source_record.get("backups", [])]
            actual_backups = [source.get("id") for source in strategy.get("backups", [])]
            if actual_backups != expected_backups:
                raise ValueError(f"{item['id']} backup sources do not match the source registry")
            expected_context = [source.get("id") for source in source_record.get("context_sources", [])]
            actual_context = [source.get("id") for source in strategy.get("context_sources", [])]
            if actual_context != expected_context:
                raise ValueError(f"{item['id']} context-only sources do not match the source registry")
            if strategy.get("automatic_substitution") is not False:
                raise ValueError(f"{item['id']} must prohibit automatic source substitution")
    strategy_policy = data.get("source_strategy_policy")
    if strategy_policy is not None:
        registry_path = path.parent / "source-registry.json"
        if not registry_path.is_file():
            raise ValueError("catalogue declares source_strategy_policy but geography/source-registry.json is missing")
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        if registry.get("schema_version") != "1.0.0":
            raise ValueError("source registry schema_version must be 1.0.0")
        registry_modules = registry.get("modules", [])
        registry_by_id = {item.get("id"): item for item in registry_modules}
        if set(registry_by_id) != EXPECTED_IDS or len(registry_modules) != len(EXPECTED_IDS):
            raise ValueError("source registry must contain exactly the 12 public geography modules")
        for item in modules:
            source_strategy = item.get("source_strategy")
            source_record = registry_by_id.get(item["id"])
            if not isinstance(source_strategy, dict) or not source_record:
                raise ValueError(f"{item['id']} is missing its source strategy")
            if source_strategy.get("measurement_group") != source_record.get("measurement_group"):
                raise ValueError(f"{item['id']} measurement group does not match the source registry")
            if source_strategy.get("primary", {}).get("id") != source_record.get("primary", {}).get("id"):
                raise ValueError(f"{item['id']} primary source does not match the source registry")
            expected_backups = [source.get("id") for source in source_record.get("backups", [])]
            actual_backups = [source.get("id") for source in source_strategy.get("backups", [])]
            if actual_backups != expected_backups:
                raise ValueError(f"{item['id']} backup sources do not match the source registry")
            if source_strategy.get("automatic_substitution") is not False:
                raise ValueError(f"{item['id']} must prohibit automatic source substitution")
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
        if item.get("type") and item["type"] not in {"tile", "wms", "geojson", "manifest", "dem"}:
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
    for phrase in ("720 × 540", "roughly 1.65 km spacing", "not a 30 m display", "vertical display scale is 8×"):
        if phrase not in elevation_note:
            raise ValueError(f"elevation-3d display_note must include current Copernicus mesh provenance: {phrase}")
    if "36 × 36" in elevation_note or "1,296 elevation points" in elevation_note:
        raise ValueError("elevation-3d display_note contains stale coarse-grid metadata")
    if "100-point" in elevation_note or "100 coordinate points" in elevation_note:
        raise ValueError("elevation-3d display_note contains stale 100-point sampling metadata")

    topography = next(item for item in modules if item.get("id") == "topography")
    topography_dataset = topography["datasets"][0]
    topography_note = topography.get("display_note", "")
    if topography.get("type") == "dem":
        if topography_dataset.get("name") != "Copernicus DEM GLO-30 public COG" or "Copernicus" not in topography_dataset.get("provider", ""):
            raise ValueError("topography DEM must identify the actual Copernicus DEM source")
        if "copernicus-dem-30m.s3.amazonaws.com" not in topography_dataset.get("url", ""):
            raise ValueError("topography DEM URL must identify the public Copernicus GLO-30 source")
        for phrase in ("720 × 540", "GLO-90 only where GLO-30 coverage is missing", "not a 30 m national display"):
            if phrase not in topography_note:
                raise ValueError(f"topography DEM display_note must document the published raster resolution and coverage: {phrase}")
    else:
        if topography_dataset.get("name") != "Esri World Hillshade" or topography_dataset.get("provider") != "Esri":
            raise ValueError("topography must identify the actual Esri World Hillshade layer source")
        if "World_Hillshade/MapServer" not in topography_dataset.get("url", ""):
            raise ValueError("topography dataset URL must identify the live Esri World Hillshade service")
        for phrase in ("not a numeric DEM", "Copernicus DEM raster processing is not part of this hillshade layer", "not a 30 m display or a 30 m slope map"):
            if phrase not in topography_note:
                raise ValueError(f"topography display_note must distinguish live hillshade from DEM/slope products: {phrase}")

    desertification = next(item for item in modules if item.get("id") == "desertification")
    desertification_note = desertification.get("display_note", "")
    for phrase in ("MODLAND QA-good (00)", "VI usefulness 0–1", "4 km × 4 km"):
        if phrase not in desertification_note:
            raise ValueError(f"desertification display_note must document the actual MODIS sample method: {phrase}")
    if desertification.get("analysis_asset_path"):
        analysis_asset = PurePosixPath(desertification["analysis_asset_path"])
        analysis_file = path.parent.parent / Path(*analysis_asset.parts)
        validate_modis_samples(analysis_file)

    # Keep the five named city series explicit so their geographic scope is auditable.
    climate = next(item for item in modules if item.get("id") == "climate")
    climate_note = climate.get("display_note", "")
    for phrase in ("five cities", "Ashgabat", "Turkmenbashi", "Dashoguz", "Mary", "Turkmenabat", "1991–2020 reference climatology", "not official station normals", "at least 80% valid daily values", "complete months", "at least 330 valid temperature days", "complete precipitation years"):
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
