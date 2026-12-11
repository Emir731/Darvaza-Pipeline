#!/usr/bin/env python3
"""Build a five-city climate backup: ECMWF IFS precipitation and ERA5-Land temperature cross-checks."""
from __future__ import annotations
import json, time
from concurrent.futures import ThreadPoolExecutor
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
NAMES=list(CITIES)
LATS=",".join(str(CITIES[n][0]) for n in NAMES)
LONS=",".join(str(CITIES[n][1]) for n in NAMES)
def fetch_batch(model,variables):
 params={"latitude":LATS,"longitude":LONS,"start_date":f"{YEAR}-01-01","end_date":f"{YEAR}-12-31",
         "daily":",".join(variables),"timezone":"UTC","models":model}
 last=None
 for attempt in range(5):
  try:
   r=requests.get("https://archive-api.open-meteo.com/v1/archive",params=params,timeout=(30,240))
   r.raise_for_status(); payload=r.json()
   records=payload if isinstance(payload,list) else [payload]
   if len(records)!=len(NAMES): raise RuntimeError(f"{model} multi-location response count {len(records)} != {len(NAMES)}")
   out={}
   for name,record in zip(NAMES,records):
    d=record.get("daily") or {}; dates=d.get("time") or []
    if len(dates)!=365: raise RuntimeError(f"{model}/{name} daily dates incomplete: {len(dates)}/365")
    monthly={}
    for month in range(1,13):
     idx=[i for i,day in enumerate(dates) if int(day[5:7])==month]; expected=len(idx)
     row={"calendar_days":expected}
     if "precipitation_sum" in variables:
      arr=d.get("precipitation_sum") or []; vals=[float(arr[i]) for i in idx if i<len(arr) and arr[i] is not None]
      if len(vals)<expected-1: raise RuntimeError(f"{model}/{name} precipitation incomplete month {month}: {len(vals)}/{expected}")
      row.update({"precipitation_sum_mm":round(sum(vals),2),"precipitation_valid_days":len(vals)})
     if "temperature_2m_mean" in variables:
      arr=d.get("temperature_2m_mean") or []; vals=[float(arr[i]) for i in idx if i<len(arr) and arr[i] is not None]
      if len(vals)<expected-1: raise RuntimeError(f"{model}/{name} temperature incomplete month {month}: {len(vals)}/{expected}")
      row.update({"temperature_mean_c":round(float(np.mean(vals)),2),"temperature_valid_days":len(vals)})
     monthly[month]=row
    out[name]={"model":model,"native_resolution":{"era5":"~0.25 degree","era5_land":"~0.1 degree","ecmwf_ifs":"~9 km"}[model],"daily_record_count":len(dates),"monthly":monthly}
   return out
  except Exception as exc:
   last=exc
   if attempt==4: raise
   delay=min(90,10*(2**attempt))
   print(f"RETRY {model} climate archive {attempt+1}/4 after {type(exc).__name__}: {str(exc)[:180]}; waiting {delay}s",flush=True)
   time.sleep(delay)
 raise RuntimeError(str(last))
def main():
 with ThreadPoolExecutor(max_workers=1) as pool:
  f_era=pool.submit(fetch_batch,"era5",["precipitation_sum","temperature_2m_mean"])
  f_ifs=pool.submit(fetch_batch,"ecmwf_ifs",["precipitation_sum"])
  f_land=pool.submit(fetch_batch,"era5_land",["temperature_2m_mean"])
  era5,ifs,land=f_era.result(),f_ifs.result(),f_land.result()
 cities={}; precip_diffs=[]; temp_diffs=[]
 for name in NAMES:
  p_rows=[]; t_rows=[]
  for month in range(1,13):
   a=era5[name]["monthly"][month]; b=ifs[name]["monthly"][month]; c=land[name]["monthly"][month]
   pd=round(b["precipitation_sum_mm"]-a["precipitation_sum_mm"],2)
   td=round(c["temperature_mean_c"]-a["temperature_mean_c"],2)
   p_rows.append({"month":month,"era5_mm":a["precipitation_sum_mm"],"ecmwf_ifs_mm":b["precipitation_sum_mm"],"ifs_minus_era5_mm":pd,"valid_days":{"era5":a["precipitation_valid_days"],"ecmwf_ifs":b["precipitation_valid_days"]}})
   t_rows.append({"month":month,"era5_mean_c":a["temperature_mean_c"],"era5_land_mean_c":c["temperature_mean_c"],"era5_land_minus_era5_c":td,"valid_days":{"era5":a["temperature_valid_days"],"era5_land":c["temperature_valid_days"]}})
   precip_diffs.append(pd); temp_diffs.append(td)
  cities[name]={"coordinates":{"latitude":CITIES[name][0],"longitude":CITIES[name][1]},"reference_era5":era5[name],
   "precipitation_backup_ecmwf_ifs":ifs[name],"temperature_backup_era5_land":land[name],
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
