#!/usr/bin/env python3
"""Build a five-city climate backup: ERA5-Land daily series cross-checked against ERA5."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import requests

OUT=Path("build/module-backups/climate")
YEAR=2021
CITIES={
 "Ashgabat":(37.9601,58.3261),
 "Turkmenbashi":(40.0222,52.9552),
 "Dashoguz":(41.8363,59.9666),
 "Mary":(37.5938,61.8303),
 "Turkmenabat":(39.0733,63.5786),
}
def fetch_daily(lat,lon,model):
 params={"latitude":lat,"longitude":lon,"start_date":f"{YEAR}-01-01","end_date":f"{YEAR}-12-31",
         "daily":"precipitation_sum,temperature_2m_mean","timezone":"UTC","models":model}
 response=requests.get("https://archive-api.open-meteo.com/v1/archive",params=params,timeout=90)
 response.raise_for_status()
 daily=response.json().get("daily") or {}
 dates=daily.get("time") or []
 precip=daily.get("precipitation_sum") or []
 temp=daily.get("temperature_2m_mean") or []
 if len(dates)!=365 or len(precip)!=365 or len(temp)!=365:
  raise RuntimeError(f"{model} daily series incomplete: dates={len(dates)} precip={len(precip)} temp={len(temp)}")
 monthly={}
 for month in range(1,13):
  idx=[i for i,d in enumerate(dates) if int(d[5:7])==month]
  p=[float(precip[i]) for i in idx if precip[i] is not None]
  t=[float(temp[i]) for i in idx if temp[i] is not None]
  expected=len(idx)
  if len(p)<expected-1 or len(t)<expected-1: raise RuntimeError(f"{model} monthly completeness below 95% for month {month}: precipitation={len(p)}/{expected}, temperature={len(t)}/{expected}")
  monthly[month]={"precipitation_sum_mm":round(float(sum(p)),2),
                  "temperature_mean_c":round(float(np.mean(t)),2),
                  "precipitation_valid_days":len(p),"temperature_valid_days":len(t),"calendar_days":expected}
 return {"model":model,"native_resolution":"ERA5 ~0.25 degree" if model=="era5" else "ERA5-Land ~0.1 degree",
         "daily_record_count":len(dates),"daily":{"time":dates,"precipitation_sum_mm":precip,"temperature_mean_c":temp},
         "monthly":monthly}
def main():
 results={}; comparisons=[]; total_pairs=0
 for name,(lat,lon) in CITIES.items():
  era5=fetch_daily(lat,lon,"era5"); land=fetch_daily(lat,lon,"era5_land")
  monthly=[]
  for month in range(1,13):
   a=era5["monthly"][month]; b=land["monthly"][month]
   row={"month":month,"era5_precipitation_mm":a["precipitation_sum_mm"],
        "era5_land_precipitation_mm":b["precipitation_sum_mm"],
        "precipitation_difference_land_minus_era5_mm":round(b["precipitation_sum_mm"]-a["precipitation_sum_mm"],2),
        "era5_temperature_mean_c":a["temperature_mean_c"],
        "era5_land_temperature_mean_c":b["temperature_mean_c"],
        "temperature_difference_land_minus_era5_c":round(b["temperature_mean_c"]-a["temperature_mean_c"],2)}
   monthly.append(row); comparisons.append(row); total_pairs+=1
  results[name]={"coordinates":{"latitude":lat,"longitude":lon},"reference_series":era5,"backup_series":land,"monthly_comparison":monthly}
 difp=np.array([x["precipitation_difference_land_minus_era5_mm"] for x in comparisons])
 dift=np.array([x["temperature_difference_land_minus_era5_c"] for x in comparisons])
 report={"schema_version":"1.0.0","module_id":"climate","generated_at":datetime.now(timezone.utc).isoformat(),
  "status":"processed_and_compared_review_pending","year":YEAR,
  "primary_map_layer":{"id":"GPM_IMERG","quantity":"precipitation rate","units":"mm/h",
   "comparison":"not directly compared with monthly city totals; temporal integration and grid alignment would be required"},
  "city_climate_series":{"reference":"Open-Meteo ERA5 reanalysis","backup":"Open-Meteo ERA5-Land reanalysis",
   "cities":results,"paired_city_months":total_pairs,
   "comparison_summary":{"precipitation_bias_land_minus_era5_mm":round(float(difp.mean()),2),
    "precipitation_mae_mm":round(float(np.abs(difp).mean()),2),
    "temperature_bias_land_minus_era5_c":round(float(dift.mean()),2),
    "temperature_mae_c":round(float(np.abs(dift).mean()),2)}},
  "limitations":["This is a five-city point-series backup, not a national gridded raster product.",
   "ERA5 and ERA5-Land are related ECMWF reanalysis products at different native grid resolutions, not independent station observations.",
   "GPM precipitation rate (mm/h) is not directly comparable with daily/monthly accumulated precipitation (mm).",
   "The 2021 comparison is a reproducible historical cross-check, not an official 1991-2020 climate normal."]}
 OUT.mkdir(parents=True,exist_ok=True)
 (OUT/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
 print(f"CLIMATE PASS: 5 city series × 2 reanalyses; {total_pairs} matched monthly comparisons")
if __name__=="__main__": main()
