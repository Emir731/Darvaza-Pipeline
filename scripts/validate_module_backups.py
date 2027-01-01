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

def optional_load(path):
    p = Path(path)
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))

def year_pair_count(rows):
    count = 0
    for row in rows or []:
        before = str(row.get("before_date") or row.get("before_acquired_at") or "")
        after = str(row.get("after_date") or row.get("after_acquired_at") or "")
        if len(before) >= 4 and len(after) >= 4 and before[:4].isdigit() and after[:4].isdigit() and before[:4] != after[:4]:
            files = row.get("files") or {}
            assets = row.get("assets") or {}
            delta_asset = files.get("delta") or assets.get("delta") or row.get("cog") or row.get("delta_cog")
            preview_asset = row.get("preview") or assets.get("delta_preview") or assets.get("preview")
            if delta_asset and preview_asset:
                count += 1
    return count

def has_static_dem_comparison(report):
    """Require a real common-pixel comparison between independently sourced static DEMs."""
    valid = []
    for row in report.get("backups", []):
        comparison = row.get("comparison", {})
        if (
            row.get("status") == "downloaded_and_processed"
            and comparison.get("status") == "comparison_only_vertical_datum_and_surface_semantics_must_be_reviewed"
            and comparison.get("overlap_pixels", 0) >= 100
        ):
            valid.append(row)
    return bool(valid)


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
    unresolved = []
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
    assert temp["processed_scene_count"] > 0
    assert temp["platform_counts"]["terra"] > 0 and temp["platform_counts"]["aqua"] > 0
    temp_pairs = temp.get("same_tile_temporal_comparisons", [])
    if not temp_pairs:
        unresolved.append("temperature: no same-tile Terra/Aqua temporal pair passed the 3-day gate")
    for x in temp["results"]:
        cog(ROOT / "temperature" / x["output"])

    change = load(ROOT / "change-detection/report.json")
    assert change["processed_composites"] > 0
    assert change["platform_counts"]["terra"] > 0 and change["platform_counts"]["aqua"] > 0
    change_pairs = change.get("same_tile_comparisons", [])
    if not change_pairs:
        unresolved.append("change-detection: no same-tile Terra/Aqua composite pair passed the 16-day gate")
    for x in change["results"]:
        cog(ROOT / "change-detection" / x["output"])

    desertification = load(ROOT / "desertification/report.json")
    assert desertification["processed_composites"] > 0
    assert desertification["platform_counts"]["terra"] > 0 and desertification["platform_counts"]["aqua"] > 0
    if not desertification.get("same_tile_comparisons"):
        unresolved.append("desertification: no temporally matched Terra/Aqua NDVI pair; same-product cross-platform only")

    # The canonical elevation report must prove real tile ingestion, not just
    # a non-zero coverage statistic or a stale raster on disk.
    elevation = load(ROOT / "topography-dem/report.json")
    primary = elevation.get("primary", {})
    elevation_primary_ok = (
        primary.get("status") == "downloaded_and_processed"
        and primary.get("quality_checks", {}).get("downloaded_items") is True
        and primary.get("quality_checks", {}).get("country_coverage_at_least_90pct") is True
        and primary.get("quality_checks", {}).get("at_least_10000_valid_pixels") is True
    )
    if not elevation_primary_ok:
        unresolved.append("elevation-3d: Copernicus primary did not pass source-ingestion QA")
    for filename in ("cop-dem-glo-30-primary.tif", "nasadem.tif", "alos-dem.tif"):
        path = ROOT / "topography-dem" / filename
        if path.is_file():
            cog(path)
        else:
            unresolved.append(f"elevation-3d: missing {filename}")
    backups = elevation.get("backups", [])
    if len(backups) < 2 or not all(
        x.get("status") == "downloaded_and_processed"
        and x.get("quality_checks", {}).get("downloaded_items") is True
        and x.get("quality_checks", {}).get("country_coverage_at_least_90pct") is True
        and x.get("quality_checks", {}).get("at_least_10000_valid_pixels") is True
        for x in backups
    ):
        unresolved.append("elevation-3d: both NASADEM and ALOS backups have not passed source-ingestion QA")

    s2 = load(ROOT / "darvaza/sentinel2/sentinel2-report.json")
    s1 = load(ROOT / "darvaza/sentinel1/sentinel1-rtc-report.json")
    landsat = load(ROOT / "darvaza/landsat/processing-report.json")

    # The Darvaza-specific surface-moisture stream is ERA5-Land reanalysis.
    # It is regional context (~9 km), never a crater-scale satellite observation.
    moisture = load(ROOT / "darvaza/surface-moisture/report.json")
    moisture_coverage = moisture.get("coverage", {})
    moisture_variables = moisture_coverage.get("variables", {})
    moisture_ok = (
        moisture.get("status") == "processed_review_pending"
        and moisture.get("module_id") == "darvaza-surface-moisture"
        and moisture_coverage.get("hour_count", 0) >= 100
        and len(moisture_variables) == 4
        and all(x.get("valid_hour_count", 0) >= 100 for x in moisture_variables.values())
        and all(x in moisture.get("outputs", []) for x in (
            "era5-land-soil-moisture-hourly.json",
            "era5-land-soil-moisture-hourly.csv",
        ))
    )
    if not moisture_ok:
        unresolved.append("darvaza-surface-moisture: ERA5-Land source/time-series QA failed")

    canonical_manifest_path = Path("build/manifest.json")
    canonical_manifest = {}
    if canonical_manifest_path.is_file():
        canonical_manifest = load(canonical_manifest_path)
    else:
        unresolved.append("darvaza: canonical Hugging Face manifest unavailable for active-fire and crater-morphology QA")
    # The canonical satellite manifest stores FIRMS evidence in observations
    # (source_id + dated CSV asset + provenance), not in time_series.thermal_activity.
    # Count only explicit FIRMS CSV assets with a real source observation and provenance.
    observations = canonical_manifest.get("observations", [])
    fire_sources = {"viirs-375m", "modis-thermal"}
    fire_csv_observations = []
    for observation in observations:
        if observation.get("source_id") not in fire_sources:
            continue
        assets = observation.get("assets", [])
        csv_assets = [
            asset for asset in assets
            if str(asset.get("href", "")).lower().endswith(".csv")
            and asset.get("media_type") == "text/csv"
        ]
        provenance = observation.get("provenance", {})
        if csv_assets and provenance.get("run_id") and provenance.get("processing_version", "").startswith("firms"):
            fire_csv_observations.append((observation, csv_assets))
    fire_csv_count = sum(len(assets) for _, assets in fire_csv_observations)
    fire_ok = fire_csv_count > 0
    # Keep crater morphology tied to its own canonical manifest contract.
    time_series = canonical_manifest.get("time_series", {})
    crater_morphology = time_series.get("crater_segmentation", {})
    morphology_ok = (
        crater_morphology.get("status") == "exploratory_candidates_not_verified"
        and crater_morphology.get("scenes_processed", 0) > 0
        and bool(crater_morphology.get("candidate_scenes"))
    )
    surface_temperature_ok = temp.get("processed_scene_count", 0) > 0
    vegetation_ndvi_ok = s2.get("processed_count", 0) > 0 or change.get("processed_composites", 0) > 0
    surface_reflectance_rows = [
        x.get("surface_reflectance", {}) for x in s2.get("results", [])
        if x.get("surface_reflectance")
    ]
    surface_reflectance_ok = bool(surface_reflectance_rows)
    for row in surface_reflectance_rows:
        for key in ("B04_red_cog", "B08_nir_cog"):
            cog(ROOT / "darvaza/sentinel2" / row[key])
    radar_ok = s1.get("processed_count", 0) > 0 and any(
        bool(x.get("products")) for x in s1.get("results", [])
    )
    land = load(ROOT / "land-cover/report.json")
    land_sources = land.get("sources", [])
    land_cover_ok = (
        any(x.get("role") == "primary" and x.get("status") == "downloaded_processed" for x in land_sources)
        and any(x.get("role") == "backup" and x.get("status") == "downloaded_processed" for x in land_sources)
    )
    terrain_ok = (
        elevation_primary_ok
        and len(backups) >= 2
        and all(x.get("status") == "downloaded_and_processed" for x in backups)
        and has_static_dem_comparison(elevation)
    )
    # A scene archive is not a year-to-year comparison. These five Darvaza
    # streams are mandatory acceptance gates and require at least one published,
    # same-variable, cross-year derived product with its source dates and asset.
    raster_pairs = optional_load(ROOT / "darvaza/change/raster-pairs-report.json")
    raster_pair_rows = raster_pairs.get("pairs", [])
    reflectance_year_pairs = year_pair_count([
        x for x in raster_pair_rows if str(x.get("product", "")).startswith("reflectance_")
    ])
    radar_year_pairs = year_pair_count([
        x for x in raster_pair_rows
        if x.get("source_id") == "sentinel-1-rtc" and x.get("product") in {"vv", "vh", "backscatter"}
    ])
    landcover_history = optional_load(ROOT / "darvaza/change/landcover-history-report.json")
    landcover_year_pairs = year_pair_count(landcover_history.get("pairs", []))
    # Crater candidate comparisons are generated by publish_crater_segmentation.py
    # and stored in the canonical manifest's change_products collection, not in a
    # local temporal-pairs-report.json. Count only dated, same-product published
    # candidate-difference records with both delta and preview asset references.
    candidate_history_rows = [
        row for row in canonical_manifest.get("change_products", [])
        if row.get("product") == "crater_morphology"
        and row.get("scientific_status") == "exploratory_candidates_not_verified"
        and row.get("change_method") == "experimental_candidate_consensus_difference"
    ]
    candidate_year_pairs = year_pair_count(candidate_history_rows)
    elevation_history = optional_load(ROOT / "topography-dem/historical-elevation-pairs-report.json")
    elevation_year_pairs = year_pair_count(elevation_history.get("pairs", []))
    # Only streams with scientifically valid dated observations are temporal
    # acceptance gates. Copernicus DEM, NASADEM and ALOS are static products;
    # their valid comparison is cross-source DEM consistency, not year-to-year
    # terrain change. Do not manufacture temporal pairs from static surfaces.
    required_year_pairs = {
        "surface-reflectance": reflectance_year_pairs,
        "radar-backscatter": radar_year_pairs,
        "land-cover": landcover_year_pairs,
        "crater-morphology": candidate_year_pairs,
    }
    for module_id, count in required_year_pairs.items():
        if count < 1:
            unresolved.append(f"darvaza:{module_id}: zero published cross-year comparison products; minimum required is 1")

    darvaza_submodules = {
        "surface-temperature": {"status": "processed_review_pending" if surface_temperature_ok else "unresolved", "source": "MODIS Terra/Aqua LST", "report": "temperature/report.json"},
        "active-fire": {"status": "processed_review_pending" if fire_ok else "unresolved", "source": "NASA FIRMS VIIRS/MODIS", "manifest_field": "observations[source_id=viirs-375m|modis-thermal].assets[*.csv]"},
        "vegetation-ndvi": {"status": "processed_review_pending" if vegetation_ndvi_ok else "unresolved", "source": "Sentinel-2 L2A or MODIS Terra/Aqua", "report": "darvaza/sentinel2/sentinel2-report.json"},
        "surface-moisture": {"status": "processed_review_pending" if moisture_ok else "unresolved", "source": "ECMWF ERA5-Land via Open-Meteo", "report": "darvaza/surface-moisture/report.json"},
        "surface-reflectance": {"status": "processed_review_pending" if surface_reflectance_ok and reflectance_year_pairs >= 1 else "unresolved", "published_year_pairs": reflectance_year_pairs, "source": "Sentinel-2 L2A / Landsat C2 L2", "report": "darvaza/landsat/processing-report.json"},
        "radar-backscatter": {"status": "processed_review_pending" if radar_ok and radar_year_pairs >= 1 else "unresolved", "published_year_pairs": radar_year_pairs, "source": "Sentinel-1 RTC", "report": "darvaza/sentinel1/sentinel1-rtc-report.json"},
        "land-cover": {"status": "processed_review_pending" if land_cover_ok and landcover_year_pairs >= 1 else "unresolved", "published_year_pairs": landcover_year_pairs, "source": "ESA WorldCover / IO LULC", "report": "land-cover/report.json"},
        "terrain-elevation": {
            "status": "processed_review_pending" if terrain_ok else "unresolved",
            "comparison_type": "static_cross_source_dem_consistency",
            "temporal_change_status": "not_available_static_dem_sources",
            "published_year_pairs": elevation_year_pairs,
            "source": "Copernicus DEM / NASADEM / ALOS",
            "report": "topography-dem/report.json",
        },
        "crater-morphology": {"status": "exploratory_candidates_not_verified" if morphology_ok and candidate_year_pairs >= 1 else "unresolved", "published_year_pairs": candidate_year_pairs, "source": "Sentinel-2 L2A candidate segmentation", "manifest_field": "time_series.crater_segmentation"},
    }
    for module_id, row in darvaza_submodules.items():
        if row["status"] in {"unresolved"}:
            unresolved.append(f"darvaza:{module_id}: source-to-publication evidence missing or QA failed")

    if not (s2["processed_count"] > 0 and s1["processed_count"] > 0 and landsat["processed_count"] > 0):
        unresolved.append("darvaza: one or more sensor products have no processed scenes")
    for x in s2.get("results", []):
        cog(ROOT / "darvaza/sentinel2" / x["cog"])
    for x in s1.get("results", []):
        for p in x.get("products", {}).values():
            cog(ROOT / "darvaza/sentinel1" / p["cog"])
    for x in landsat.get("results", []):
        for p in x.get("products", {}).values():
            if p.get("cog"):
                cog(ROOT / "darvaza/landsat" / p["cog"])

    rivers = load(ROOT / "rivers/report.json")
    if rivers.get("primary_features", 0) <= 0 or rivers.get("backup_features", 0) <= 0:
        unresolved.append("rivers: OSM/HydroRIVERS national network comparison unavailable")
    elif rivers.get("comparison", {}).get("status") not in ("compared_with_tolerance_not_ground_truth", "insufficient_features"):
        unresolved.append("rivers: vector comparison did not pass its geometry gate")

    topography = load(ROOT / "topography/report.json")
    topo_primary = topography.get("elevation_model_primary") or {}
    topo_backups = topography.get("backups", [])
    if topo_primary.get("status") != "processed" or len([x for x in topo_backups if x.get("status") == "processed"]) < 2:
        unresolved.append("topography: Copernicus, NASADEM and ALOS have not all passed processing")
    for x in topography.get("dem_sources", []):
        if x.get("status") == "processed":
            cog(ROOT / "topography" / x["elevation_cog"])
            cog(ROOT / "topography" / x["hillshade_cog"])
    for pair in topography.get("comparison", {}).get("pairwise_comparisons", []):
        if pair.get("difference_cog"):
            cog(ROOT / "topography" / pair["difference_cog"])
    if not any(x.get("status") == "same_measurement_pairwise_dem_comparison_review_pending"
               for x in topography.get("comparison", {}).get("pairwise_comparisons", [])):
        unresolved.append("topography: no pairwise DEM comparison passed the overlap gate")

    if not any(x.get("role") == "primary" and x.get("status") == "downloaded_processed" for x in land_sources):
        unresolved.append("land-cover: ESA WorldCover primary missing")
    if not any(x.get("role") == "backup" and x.get("status") == "downloaded_processed"
               and x.get("coverage_fraction", 0) >= 0.80 for x in land_sources):
        unresolved.append("land-cover: IO LULC backup did not pass the 80% coverage gate")
    for x in land_sources:
        if x.get("status") == "downloaded_processed":
            cog(ROOT / "land-cover" / x["cog"])

    geology = load(ROOT / "geology/report.json")
    if geology.get("status") != "independent_backup_processed":
        unresolved.append("geology: AFEAD backup has no validated national intersection")

    water = load(ROOT / "water/report.json")
    caspian = load(ROOT / "caspian-coast/report.json")
    water_source_gaps = []
    for module_report, folder in ((water, "water"), (caspian, "caspian-coast")):
        primary = module_report.get("primary", {})
        module_primary_ok = (
            primary.get("id") == "SENTINEL2_L2A_NDWI"
            and primary.get("valid_pixels", 0) >= 100
            and primary.get("cog")
        )
        landsat_backup = next((x for x in module_report.get("backups", [])
            if x.get("source_id") == "LANDSAT_C2_L2_NDWI"), {})
        backup_ok = (
            landsat_backup.get("status") == "processed"
            and landsat_backup.get("valid_pixels", 0) >= 100
            and landsat_backup.get("cog")
        )
        comparison = module_report.get("comparison", {}).get("metrics", {})
        comparison_ok = (
            comparison.get("status") == "compared_not_ground_truth"
            and comparison.get("overlap_pixels", 0) >= 100
        )
        if not module_primary_ok:
            unresolved.append(f"{folder}: Sentinel-2 primary NDWI did not pass valid-pixel/COG QA")
        if not backup_ok:
            unresolved.append(f"{folder}: independent Landsat same-variable NDWI backup did not pass QA")
        if not comparison_ok:
            unresolved.append(f"{folder}: Sentinel-2/Landsat same-variable comparison did not pass overlap QA")
        if primary.get("cog"):
            cog(ROOT / folder / primary["cog"])
        if landsat_backup.get("cog"):
            cog(ROOT / folder / landsat_backup["cog"])
        optional_jrc = module_report.get("optional_reference", {})
        if optional_jrc.get("status") != "available":
            water_source_gaps.append(f"{folder}: optional JRC monthly reference unavailable; optical cross-sensor QA retained")
        for x in module_report.get("backups", []):
            if x.get("status") == "processed_context_only" and x.get("cog"):
                cog(ROOT / folder / x["cog"])


    remaining = load(ROOT / "remaining-modules-summary.json")
    for module_id, module_status in remaining.get("modules", {}).items():
        if module_status != "processed_review_pending":
            unresolved.append(f"{module_id}: {module_status}")

    unique_unresolved = list(dict.fromkeys(unresolved))
    status = ("all_available_site_module_streams_processed_with_unresolved_items" if unique_unresolved else ("all_21_site_module_streams_automated_qa_passed_with_explicit_source_gaps" if water_source_gaps else "all_21_site_module_streams_automated_qa_passed"))
    summary = {
        "schema_version": "1.2.0",
        "status": status,
        "module_count": 21,
        "geography_module_count": 12,
        "darvaza_submodule_count": 9,
        "site_module_scope": [
            "topography", "desertification", "rivers", "water", "land-cover", "geology",
            "elevation-3d", "caspian-coast", "climate", "change-detection", "temperature", "darvaza",
            "darvaza/surface-temperature", "darvaza/active-fire", "darvaza/vegetation-ndvi", "darvaza/surface-moisture",
            "darvaza/surface-reflectance", "darvaza/radar-backscatter", "darvaza/land-cover", "darvaza/terrain-elevation", "darvaza/crater-morphology"
        ],
        "darvaza_submodules": darvaza_submodules,
        "modules": {
            "topography": {"status": "processed_review_pending" if topo_primary.get("status") == "processed" else "unresolved", "dem_sources": len(topography.get("dem_sources", [])), "report": "topography/report.json"},
            "desertification": {"status": desertification["status"], "composites": desertification["processed_composites"], "comparison_pairs": len(desertification.get("same_tile_comparisons", [])), "report": "desertification/report.json"},
            "rivers": {"status": "processed_review_pending" if rivers.get("backup_features", 0) > 0 else "unresolved", "primary_features": rivers.get("primary_features"), "backup_features": rivers.get("backup_features"), "comparison": rivers.get("comparison"), "report": "rivers/report.json"},
            "water": {"status": "processed_review_pending" if water.get("primary", {}).get("id") == "SENTINEL2_L2A_NDWI" and any(x.get("source_id") == "LANDSAT_C2_L2_NDWI" and x.get("status") == "processed" for x in water.get("backups", [])) else "unresolved", "backups": water.get("backups"), "report": "water/report.json"},
            "land-cover": {"status": "processed_review_pending" if any(x.get("role") == "backup" and x.get("status") == "downloaded_processed" for x in land_sources) else "unresolved", "sources": land_sources, "report": "land-cover/report.json"},
            "geology": {"status": geology.get("status"), "report": "geology/report.json"},
            "elevation-3d": {"status": "processed_review_pending" if elevation_primary_ok and len(backups) >= 2 else "unresolved", "backups": backups, "report": "topography-dem/report.json"},
            "caspian-coast": {"status": "processed_review_pending" if caspian.get("primary", {}).get("id") == "SENTINEL2_L2A_NDWI" and any(x.get("source_id") == "LANDSAT_C2_L2_NDWI" and x.get("status") == "processed" for x in caspian.get("backups", [])) else "unresolved", "backups": caspian.get("backups"), "report": "caspian-coast/report.json"},
            "climate": {"status": climate["status"], "city_series": 5, "paired_city_months_per_variable": 60, "report": "climate/report.json"},
            "change-detection": {"status": change["status"], "composites": change["processed_composites"], "comparison_pairs": len(change_pairs), "report": "change-detection/report.json"},
            "temperature": {"status": temp["status"], "scenes": temp["processed_scene_count"], "comparison_pairs": len(temp_pairs), "report": "temperature/report.json"},
            "darvaza": {"status": "processed_and_qa_passed" if landsat["processed_count"] > 0 and s1["processed_count"] > 0 and s2["processed_count"] > 0 else "unresolved", "landsat_scenes": landsat["processed_count"], "sentinel1_rtc_scenes": s1["processed_count"], "sentinel2_scenes": s2["processed_count"], "report": "darvaza/report.json"}
        },
        "unresolved_modules": unique_unresolved,
        "optional_source_gaps": water_source_gaps,
        "remaining_module_summary": remaining,
        "policy": "No cross-variable substitution, averaging or automatic fusion. Every sensor and source is retained separately; comparisons require compatible physical variables and observation windows.",
        "scientific_limitations": [
            "Five-city ERA5 comparisons are not national station validation.",
            "MODIS Terra/Aqua LST overpasses are not simultaneous; clear-sky QA applies.",
            "NDVI differences are vegetation-condition screening signals, not proof of desertification or land degradation.",
            "Terra and Aqua share the MODIS instrument family; this is a cross-platform check, not independent-sensor validation.",
            "Sentinel-1 backscatter, Sentinel-2 NDWI and Landsat surface temperature are different physical measurements and are not fused.",
            "HydroRIVERS and OSM use different network inclusion rules; comparison is structural, not discharge validation.",
            "Land-cover class legends differ; agreement is a broad crosswalk screening metric, not a formal accuracy assessment.",
            "DEM products may use different vertical datums and DSM/DTM semantics; pairwise differences are not ground-truth accuracy.",
            "Copernicus DEM, NASADEM and ALOS are static elevation products; no year-to-year terrain change is claimed without dated repeat elevation observations.",
            "Geology fault compilations have different scales and source lineage; missing mapped traces do not prove absence of faults.",
            "JRC monthly surface-water classification is not a groundwater-depth or long-term occurrence substitute.",
            "All successful processing remains review-pending; no ground-truth accuracy claim is made.",
            "ERA5-Land soil moisture is approximately 9 km regional reanalysis context, not a crater-scale or direct satellite measurement.",
            "Darvaza submodule status requires source-specific reports or canonical manifest evidence; UI presence alone is insufficient."
        ]
    }
    (ROOT / "darvaza/report.json").write_text(json.dumps({"landsat": landsat, "sentinel1_rtc": s1, "sentinel2_l2a": s2}, indent=2, ensure_ascii=False) + "\n")
    (ROOT / "module-backup-qa.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if unique_unresolved:
        raise SystemExit("STRICT SITE MODULE QA FAILED: one or more of the 21 site module streams lacks required source-to-publication evidence; see unresolved_modules above. No incomplete site module set may be published as final.")

if __name__ == "__main__":
    main()
