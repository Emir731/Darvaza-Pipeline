#!/usr/bin/env python3
"""Build a five-city climate backup: ECMWF IFS precipitation and ERA5-Land temperature cross-checks."""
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
def fetch_daily(lat,lon,model,require_precip,require_temp):
 params={"latitude":lat,"longitude":lon,"start_date":f"{YEAR}-01-01","end_date":f"{YEAR}-12-31",
         "daily":"precipitation_sum,temperature_2m_mean","timezone":"UTC","models":model}
 r=requests.get("https://archive-api.open-meteo.com/v1/archive",params=params,timeout=90); r.raise_for_status()
 daily=r.json().get("daily") or {}; dates=daily.get("time") or []
 precip=daily.get("precipitation_sum") or []; temp=daily.get("temperature_2m_mean") or []
 if len(dates)!=365: raise RuntimeError(f"{model} daily dates incomplete: {len(dates)}/365")
 monthly={}
 for month in range(1,13):
  idx=[i for i,d in enumerate(dates) if int(d[5:7])==month]; expected=len(idx)
  p=[float(precip[i]) for i in idx if i<len(precip) and precip[i] is not None]
  t=[float(temp[i]) for i in idx if i<len(temp) and temp[i] is not None]
  if require_precip and len(p)<expected-1: raise RuntimeError(f"{model} precipitation incomplete month {month}: {len(p)}/{expected}")
  if require_temp and len(t)<expected-1: raise RuntimeError(f"{model} temperature incomplete month {month}: {len(t)}/{expected}")
  monthly[month]={
   "precipitation_sum_mm":round(float(sum(p)),2) if p else None,
   "precipitation_valid_days":len(p),
   "temperature_mean_c":round(float(np.mean(t)),2) if t else None,
   "temperature_valid_days":len(t),"calendar_days":expected}
 return {"model":model,"native_resolution":{"era5":"~0.25 degree","era5_land":"~0.1 degree","ecmwf_ifs":"~9 km"}[model],
         "daily_record_count":len(dates),"monthly":monthly}
def main():
 cities={}; precip_diffs=[]; temp_diffs=[]
 for name,(lat,lon) in CITIES.items():
  era5=fetch_daily(lat,lon,"era5",True,True)
  ifs=fetch_daily(lat,lon,"ecmwf_ifs",True,False)
  land=fetch_daily(lat,lon,"era5_land",False,True)
  p_rows=[]; t_rows=[]
  for month in range(1,13):
   a=era5["monthly"][month]; b=ifs["monthly"][month]; c=land["monthly"][month]
   pd=round(b["precipitation_sum_mm"]-a["precipitation_sum_mm"],2)
   td=round(c["temperature_mean_c"]-a["temperature_mean_c"],2)
   p_rows.append({"month":month,"era5_mm":a["precipitation_sum_mm"],"ecmwf_ifs_mm":b["precipitation_sum_mm"],"ifs_minus_era5_mm":pd,"valid_days":{"era5":a["precipitation_valid_days"],"ecmwf_ifs":b["precipitation_valid_days"]}})
   t_rows.append({"month":month,"era5_mean_c":a["temperature_mean_c"],"era5_land_mean_c":c["temperature_mean_c"],"era5_land_minus_era5_c":td,"valid_days":{"era5":a["temperature_valid_days"],"era5_land":c["temperature_valid_days"]}})
   precip_diffs.append(pd); temp_diffs.append(td)
  cities[name]={"coordinates":{"latitude":lat,"longitude":lon},"reference_era5":era5,
   "precipitation_backup_ecmwf_ifs":ifs,"temperature_backup_era5_land":land,
   "precipitation_monthly_comparison":p_rows,"temperature_monthly_comparison":t_rows}
 report={"schema_version":"1.0.0","module_id":"climate","generated_at":datetime.now(timezone.utc).isoformat(),
  "status":"processed_and_compared_review_pending","year":YEAR,
  "primary_map_layer":{"id":"GPM_IMERG","quantity":"precipitation rate","units":"mm/h","comparison":"not directly compared with monthly city totals; temporal integration and grid alignment would be required"},
  "city_climate_series":{"reference":"Open-Meteo ERA5","cities":cities,"paired_city_months_per_variable":60,
   "comparison_summary":{"precipitation_backup":"ECMWF IFS (~9 km) vs ERA5 (~25 km)","precipitation_bias_ifs_minus_era5_mm":round(float(np.mean(precip_diffs)),2),"precipitation_mae_mm":round(float(np.mean(np.abs(precip_diffs))),2),
    "temperature_backup":"ERA5-Land (~11 km) vs ERA5 (~25 km)","temperature_bias_land_minus_era5_c":round(float(np.mean(temp_diffs)),2),"temperature_mae_c":round(float(np.mean(np.abs(temp_diffs))),2)}},
  "limitations":["Five-city point series are not a national gridded backup or station observations.",
   "ERA5, ERA5-Land and ECMWF IFS are related ECMWF model/reanalysis products at different resolutions; they are cross-checks, not ground truth.",
   "ERA5-Land precipitation is not used because the archive endpoint does not expose a complete daily precipitation series for that model; IFS supplies the precipitation cross-check.",
   "GPM mm/h and accumulated mm are different temporal quantities and are not compared directly.",
   "The 2021 comparison is a reproducible historical cross-check, not an official 1991-2020 climate normal."]}
 OUT.mkdir(parents=True,exist_ok=True); (OUT/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
 print("CLIMATE PASS: 5 city series; 60 ERA5/IFS precipitation pairs and 60 ERA5/ERA5-Land temperature pairs")
if __name__=="__main__": main()
