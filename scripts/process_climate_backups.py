#!/usr/bin/env python3
"""Build a national monthly precipitation backup from TerraClimate and compare city samples with ERA5."""
from __future__ import annotations
import json, os
from datetime import datetime, timezone
from pathlib import Path
import numpy as np, requests, rasterio, xarray as xr
from rasterio.transform import from_origin
from rasterio.features import geometry_mask
from rasterio.shutil import copy as rio_copy
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

BOUNDARY=Path(os.getenv("DATA_REPO","data-source"))/"geography/assets/turkmenistan-adm0.geojson"
OUT=Path(os.getenv("CLIMATE_OUTPUT","build/module-backups/climate"))
YEAR=2021
ZARR="https://cpdataeuwest.blob.core.windows.net/cpdata/terraclimate.zarr"
CITIES={"Ashgabat":(37.9601,58.3261),"Turkmenbashi":(40.0222,52.9552),"Dashoguz":(41.8363,59.9666),"Mary":(37.5938,61.8303),"Turkmenabat":(39.0733,63.5786)}
def write_cog(a,transform,path,tags):
 a=np.asarray(a,dtype=np.float32); valid=np.isfinite(a); path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_name(path.stem+"_raw.tif")
 profile={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,"dtype":"float32","crs":"EPSG:4326","transform":transform,"nodata":-9999.,"compress":"deflate","tiled":True}
 try:
  with rasterio.open(tmp,"w",**profile) as d: d.write(np.where(valid,a,-9999.),1); d.update_tags(**tags)
  rio_copy(tmp,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="AVERAGE")
 finally: tmp.unlink(missing_ok=True)
 with rasterio.open(path) as d:
  assert d.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")=="COG" and d.crs
 return {"path":path.name,"valid_pixels":int(valid.sum()),"width":a.shape[1],"height":a.shape[0]}
def era5_months(lat,lon):
 r=requests.get("https://archive-api.open-meteo.com/v1/archive",params={"latitude":lat,"longitude":lon,"start_date":f"{YEAR}-01-01","end_date":f"{YEAR}-12-31","daily":"precipitation_sum","timezone":"UTC","models":"era5"},timeout=90)
 r.raise_for_status(); d=r.json()["daily"]; out={m:0. for m in range(1,13)}; counts={m:0 for m in range(1,13)}
 for day,val in zip(d["time"],d["precipitation_sum"]):
  if val is not None: m=int(day[5:7]); out[m]+=float(val); counts[m]+=1
 if any(n<25 for n in counts.values()): raise RuntimeError(f"ERA5 daily completeness failure: {counts}")
 return out,counts
def main():
 p=json.loads(BOUNDARY.read_text()); geom=unary_union([shape(f["geometry"]) for f in (p.get("features") or [p]) if f.get("geometry")]); w,s,e,n=geom.bounds
 ds=xr.open_zarr(ZARR,consolidated=True,chunks=None)
 try:
  sub=ds["ppt"].sel(time=slice(f"{YEAR}-01-01",f"{YEAR}-12-01"),lon=slice(w,e),lat=slice(s,n))
  if sub.sizes.get("time")!=12: raise RuntimeError("TerraClimate must provide all 12 months for 2021")
  lons=np.asarray(sub.lon); lats=np.asarray(sub.lat); dx=float(np.median(np.diff(lons))); dy=float(np.median(np.diff(lats)))
  transform=from_origin(float(lons[0]-dx/2),float(lats[-1]+dy/2),dx,dy)
  inside=geometry_mask([mapping(geom)],out_shape=(len(lats),len(lons)),transform=transform,invert=True)
  months={}; products=[]
  for i in range(12):
   date=np.datetime_as_string(sub.time.values[i],unit="D"); a=np.flipud(np.asarray(sub.isel(time=i).values,dtype=np.float32)); a[~inside]=np.nan
   if np.isfinite(a).sum()<100: raise RuntimeError(f"National coverage too low: {date}")
   months[int(date[5:7])]=a
   products.append(write_cog(a,transform,OUT/f"terraclimate-ppt-{date[:7]}.tif",{"source":"TerraClimate","variable":"ppt","units":"mm/month","month":date,"native_resolution":"~4 km","status":"monthly_climate_estimate"}))
  city_reports={}; pair_count=0
  for name,(lat,lon) in CITIES.items():
   era,counts=era5_months(lat,lon); iy=int(np.argmin(np.abs(lats-lat))); ix=int(np.argmin(np.abs(lons-lon))); vals=[]; row=len(lats)-1-iy
   for m in range(1,13):
    tc=float(months[m][row,ix]); ev=float(era[m])
    if not np.isfinite(tc): raise RuntimeError(f"TerraClimate sample masked at {name}/{m}")
    vals.append({"month":m,"terraclimate_mm":round(tc,2),"era5_mm":round(ev,2),"difference_mm":round(tc-ev,2),"era5_valid_days":counts[m]}); pair_count+=1
   dif=np.array([v["difference_mm"] for v in vals])
   city_reports[name]={"sample_coordinates":{"latitude":lat,"longitude":lon},"terraclimate_cell_center":{"latitude":round(float(lats[iy]),5),"longitude":round(float(lons[ix]),5)},"sampling":"nearest cell; no interpolation","monthly":vals,"bias_mm":round(float(dif.mean()),2),"mae_mm":round(float(np.abs(dif).mean()),2),"rmse_mm":round(float(np.sqrt(np.mean(dif**2))),2)}
  report={"schema_version":"1.0.0","module_id":"climate","generated_at":datetime.now(timezone.utc).isoformat(),"status":"processed_and_compared_review_pending","year":YEAR,
   "primary_map_layer":{"id":"GPM_IMERG","quantity":"precipitation rate","units":"mm/h","comparison":"not directly comparable with mm/month without time integration"},
   "backup_products":[{"id":"TERRACLIMATE_PPT","quantity":"monthly precipitation accumulation","units":"mm/month","native_resolution":"~4 km","archive_end":"2021-12","processed_months":12,"products":products}],
   "comparison":{"reference":"Open-Meteo ERA5 daily precipitation_sum aggregated by calendar month","paired_city_months":pair_count,"cities":city_reports,"interpretation":"Two independent gridded/reanalysis estimates; differences retained, not averaged."},
   "limitations":["TerraClimate public archive currently ends in 2021; latest complete archive year used.","Five city samples are not a national validation grid.","GPM mm/h rate layer is not compared directly with monthly totals.","Neither product is an official rain-gauge observation."]}
  OUT.mkdir(parents=True,exist_ok=True); (OUT/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
  print(f"CLIMATE PASS: 12 monthly COGs; {pair_count} ERA5/TerraClimate city-month comparisons")
 finally: ds.close()
if __name__=="__main__": main()
