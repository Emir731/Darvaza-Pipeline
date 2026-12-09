#!/usr/bin/env python3
"""Hard QA gates and manifest for the four requested module backup streams."""
from __future__ import annotations
import json
from pathlib import Path
import rasterio
ROOT=Path("build/module-backups")
def load(path):
 p=Path(path)
 if not p.is_file(): raise RuntimeError(f"Required report missing: {p}")
 return json.loads(p.read_text(encoding="utf-8"))
def cog(path):
 p=Path(path)
 if not p.is_file() or p.stat().st_size<1000: raise RuntimeError(f"COG missing/empty: {p}")
 with rasterio.open(p) as ds:
  if ds.count!=1 or ds.crs is None or ds.width<2 or ds.height<2: raise RuntimeError(f"Invalid raster metadata: {p}")
  if ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")!="COG": raise RuntimeError(f"Not a COG: {p}")
  if ds.nodata is None: raise RuntimeError(f"No NoData metadata: {p}")
def main():
 climate=load(ROOT/"climate/report.json")
 assert climate["status"]=="processed_and_compared_review_pending"
 assert climate["city_climate_series"]["paired_city_months_per_variable"]==60
 assert len(climate["city_climate_series"]["cities"])==5
 for city in climate["city_climate_series"]["cities"].values():
  assert city["reference_era5"]["daily_record_count"]==365
  assert city["precipitation_backup_ecmwf_ifs"]["daily_record_count"]==365
  assert city["temperature_backup_era5_land"]["daily_record_count"]==365
  assert len(city["precipitation_monthly_comparison"])==12
  assert len(city["temperature_monthly_comparison"])==12
 temp=load(ROOT/"temperature/report.json")
 assert temp["status"]=="processed_and_compared_review_pending" and temp["processed_scene_count"]>0
 assert temp["platform_counts"]["terra"]>0 and temp["platform_counts"]["aqua"]>0
 for x in temp["results"]: cog(ROOT/"temperature"/x["output"])
 change=load(ROOT/"change-detection/report.json")
 assert change["status"]=="processed_and_compared_review_pending" and change["processed_composites"]>0
 assert change["platform_counts"]["terra"]>0 and change["platform_counts"]["aqua"]>0
 for x in change["results"]: cog(ROOT/"change-detection"/x["output"])
 s2=load(ROOT/"darvaza/sentinel2/sentinel2-report.json")
 s1=load(ROOT/"darvaza/sentinel1/sentinel1-rtc-report.json")
 landsat=load(ROOT/"darvaza/landsat/processing-report.json")
 assert s2["processed_count"]>0 and s1["processed_count"]>0 and landsat["processed_count"]>0
 for x in s2["results"]: cog(ROOT/"darvaza/sentinel2"/x["cog"])
 for x in s1["results"]:
  for p in x["products"].values(): cog(ROOT/"darvaza/sentinel1"/p["cog"])
 for x in landsat["results"]:
  for p in x["products"].values(): cog(ROOT/"darvaza/landsat"/p["cog"])
 summary={
  "schema_version":"1.0.0","status":"all_four_module_backup_streams_processed_and_qa_passed",
  "modules":{
   "climate":{"status":climate["status"],"city_series":5,"era5_ifs_precipitation_pairs":60,"era5_era5land_temperature_pairs":60,"report":"climate/report.json"},
   "temperature":{"status":temp["status"],"scenes":temp["processed_scene_count"],"terra_aqua_tile_pairs":len(temp["same_day_tile_comparisons"]),"report":"temperature/report.json"},
   "change-detection":{"status":change["status"],"composites":change["processed_composites"],"terra_aqua_tile_pairs":len(change["same_tile_comparisons"]),"report":"change-detection/report.json"},
   "darvaza":{"status":"processed_and_qa_passed","landsat_scenes":landsat["processed_count"],"sentinel1_rtc_scenes":s1["processed_count"],"sentinel2_scenes":s2["processed_count"],"report":"darvaza/report.json"}
  },
  "policy":"No cross-variable substitution, averaging or automatic fusion. Each source and sensor product remains separate; differences and QA are retained.",
  "scientific_limitations":[
   "TerraClimate currently ends in 2021; five-city ERA5 comparisons are not national station validation.",
   "GPM mm/h precipitation rate is not compared directly with monthly mm totals.",
   "MODIS Terra/Aqua LST overpasses are not simultaneous; clear-sky QA applies.",
   "NDVI differences are screening signals, not proof of desertification or land change.",
   "Sentinel-1 backscatter, Sentinel-2 NDVI and Landsat land-surface temperature are different physical measurements and are not fused.",
   "Darvaza products cover the crater AOI only, not the whole country.",
   "All scientific validation remains review-pending; successful processing is not a claim of ground-truth accuracy."
  ]
 }
 (ROOT/"darvaza/report.json").write_text(json.dumps({"landsat":landsat,"sentinel1_rtc":s1,"sentinel2_l2a":s2},indent=2,ensure_ascii=False)+"\n")
 (ROOT/"module-backup-qa.json").write_text(json.dumps(summary,indent=2,ensure_ascii=False)+"\n")
 print(json.dumps(summary,indent=2,ensure_ascii=False))
if __name__=="__main__": main()
