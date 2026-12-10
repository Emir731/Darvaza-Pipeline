#!/usr/bin/env python3
"""Hard QA gates and manifest for national geography backup streams."""
from __future__ import annotations
import json
from pathlib import Path
import rasterio

ROOT = Path("build/module-backups")

def load(path):
    p = Path(path)
    if not p.is_file():
        raise RuntimeError(f"Required report missing: {p}")
    return json.loads(p.read_text(encoding="utf-8"))

def cog(path):
    p = Path(path)
    if not p.is_file() or p.stat().st_size < 1000:
        raise RuntimeError(f"COG missing/empty: {p}")
    with rasterio.open(p) as ds:
        if ds.count != 1 or ds.crs is None or ds.width < 2 or ds.height < 2:
            raise RuntimeError(f"Invalid raster metadata: {p}")
        if ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") != "COG":
            raise RuntimeError(f"Not a COG: {p}")
        if ds.nodata is None:
            raise RuntimeError(f"No NoData metadata: {p}")

def main():
    climate = load(ROOT / "climate/report.json")
    assert climate["status"] == "processed_and_compared_review_pending"
    assert climate["city_climate_series"]["paired_city_months_per_variable"] == 60
    assert len(climate["city_climate_series"]["cities"]) == 5
    for city in climate["city_climate_series"]["cities"].values():
        assert city["reference_era5"]["daily_record_count"] == 365
        assert city["precipitation_backup_ecmwf_ifs"]["daily_record_count"] == 365
        assert city["temperature_backup_era5_land"]["daily_record_count"] == 365
        assert len(city["precipitation_monthly_comparison"]) == 12
        assert len(city["temperature_monthly_comparison"]) == 12

    temp = load(ROOT / "temperature/report.json")
    assert temp["status"] == "processed_and_compared_review_pending" and temp["processed_scene_count"] > 0
    assert len(temp["same_tile_temporal_comparisons"]) > 0
    assert temp["platform_counts"]["terra"] > 0 and temp["platform_counts"]["aqua"] > 0
    for x in temp["results"]:
        cog(ROOT / "temperature" / x["output"])

    change = load(ROOT / "change-detection/report.json")
    assert change["status"] == "processed_and_compared_review_pending" and change["processed_composites"] > 0
    assert len(change["same_tile_comparisons"]) > 0
    assert change["platform_counts"]["terra"] > 0 and change["platform_counts"]["aqua"] > 0
    for x in change["results"]:
        cog(ROOT / "change-detection" / x["output"])

    s2 = load(ROOT / "darvaza/sentinel2/sentinel2-report.json")
    s1 = load(ROOT / "darvaza/sentinel1/sentinel1-rtc-report.json")
    landsat = load(ROOT / "darvaza/landsat/processing-report.json")
    assert s2["processed_count"] > 0 and s1["processed_count"] > 0 and landsat["processed_count"] > 0
    for x in s2["results"]:
        cog(ROOT / "darvaza/sentinel2" / x["cog"])
    for x in s1["results"]:
        for p in x["products"].values():
            cog(ROOT / "darvaza/sentinel1" / p["cog"])
    for x in landsat["results"]:
        for p in x["products"].values():
            cog(ROOT / "darvaza/landsat" / p["cog"])

    rivers = load(ROOT / "rivers/report.json")
    assert rivers["primary_features"] > 0 and rivers["backup_features"] > 0
    assert rivers["comparison"]["status"] in ("compared_with_tolerance_not_ground_truth", "insufficient_features")

    topography = load(ROOT / "topography/report.json")
    assert topography.get("status") != "processing_failed", f"Topography processing failed: {topography.get('error')}"
    assert any(x.get("status") == "processed" for x in topography["backups"])
    for x in topography["backups"]:
        if x.get("status") == "processed":
            cog(ROOT / "topography" / x["elevation_cog"])
            cog(ROOT / "topography" / x["hillshade_cog"])
    if topography.get("comparison", {}).get("status") == "same_measurement_pairwise_dem_comparison_review_pending":
        cog(ROOT / "topography" / topography["comparison"]["difference_cog"])

    land = load(ROOT / "land-cover/report.json")
    assert land.get("status") != "processing_failed", f"Land-cover processing failed: {land.get('error')}"
    assert any(x.get("role") == "primary" and x.get("status") == "downloaded_processed" for x in land["sources"])
    assert any(x.get("role") == "backup" and x.get("status") == "downloaded_processed" for x in land["sources"])
    for x in land["sources"]:
        if x.get("status") == "downloaded_processed":
            cog(ROOT / "land-cover" / x["cog"])

    geology = load(ROOT / "geology/report.json")
    assert geology.get("status") == "independent_backup_processed", f"Geology independent backup failed: {geology.get('status')} {geology.get('comparison')}"
    water = load(ROOT / "water/report.json")
    caspian = load(ROOT / "caspian-coast/report.json")
    for module_report, folder in ((water, "water"), (caspian, "caspian-coast")):
        assert module_report.get("status") != "processing_failed", f"{folder} processing failed: {module_report.get('error')}"
        assert module_report["primary"]["valid_pixels"] > 0
        assert any(x.get("status") == "processed" for x in module_report["backups"])
        for x in module_report["backups"]:
            if x.get("status") == "processed":
                cog(ROOT / folder / x["cog"])

    remaining = load(ROOT / "remaining-modules-summary.json")
    unresolved = []
    if geology.get("status") != "independent_backup_processed":
        unresolved.append("geology")
    status = "all_available_module_streams_processed_with_explicit_gaps" if unresolved else "all_module_streams_processed_review_pending"
    summary = {
        "schema_version": "1.1.0",
        "status": status,
        "modules": {
            "climate": {"status": climate["status"], "city_series": 5, "precipitation_pairs": 60, "temperature_pairs": 60, "report": "climate/report.json"},
            "temperature": {"status": temp["status"], "scenes": temp["processed_scene_count"], "report": "temperature/report.json"},
            "change-detection": {"status": change["status"], "composites": change["processed_composites"], "report": "change-detection/report.json"},
            "darvaza": {"status": "processed_and_qa_passed", "landsat_scenes": landsat["processed_count"], "sentinel1_rtc_scenes": s1["processed_count"], "sentinel2_scenes": s2["processed_count"], "report": "darvaza/report.json"},
            "topography": {"status": "processed_review_pending", "backups": len([x for x in topography["backups"] if x.get("status") == "processed"]), "report": "topography/report.json"},
            "rivers": {"status": "processed_review_pending", "primary_features": rivers["primary_features"], "backup_features": rivers["backup_features"], "comparison": rivers["comparison"], "report": "rivers/report.json"},
            "land-cover": {"status": "processed_review_pending", "sources": land["sources"], "report": "land-cover/report.json"},
            "geology": {"status": geology.get("status"), "report": "geology/report.json"},
            "water": {"status": "processed_review_pending", "backups": water["backups"], "report": "water/report.json"},
            "caspian-coast": {"status": "processed_review_pending", "backups": caspian["backups"], "report": "caspian-coast/report.json"}
        },
        "unresolved_modules": unresolved,
        "remaining_module_summary": remaining,
        "policy": "No cross-variable substitution, averaging or automatic fusion. Each source and sensor product remains separate; differences and QA are retained.",
        "scientific_limitations": [
            "Five-city ERA5 comparisons are not national station validation.",
            "MODIS Terra/Aqua LST overpasses are not simultaneous; clear-sky QA applies.",
            "NDVI differences are screening signals, not proof of desertification or land change.",
            "Sentinel-1 backscatter, Sentinel-2 NDWI and Landsat surface temperature are different physical measurements and are not fused.",
            "HydroRIVERS and OSM use different network inclusion rules; comparison is structural, not discharge validation.",
            "Land-cover class legends differ; no pixel-accuracy claim is made without a documented crosswalk.",
            "Topographic hillshade intensity comparison is not elevation accuracy validation.",
            "Geology remains unresolved if no independent active-fault dataset intersects Turkmenistan.",
            "JRC monthly surface-water classification is not a groundwater-depth or long-term occurrence substitute.",
            "All successful processing remains review-pending; it is not a claim of ground-truth accuracy."
        ]
    }
    (ROOT / "darvaza/report.json").write_text(json.dumps({"landsat": landsat, "sentinel1_rtc": s1, "sentinel2_l2a": s2}, indent=2, ensure_ascii=False) + "\n")
    (ROOT / "module-backup-qa.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()
