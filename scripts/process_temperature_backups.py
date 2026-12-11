#!/usr/bin/env python3
"""Process MODIS Terra/Aqua daily LST backups with QC and same-day tile comparisons."""
from __future__ import annotations
import json, os, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import planetary_computer, rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.warp import transform_geom, reproject, Resampling
from rasterio.shutil import copy as rio_copy
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

BOUNDARY=Path(os.getenv("DATA_REPO","data-source"))/"geography/assets/turkmenistan-adm0.geojson"
OUT=Path(os.getenv("TEMPERATURE_OUTPUT","build/module-backups/temperature"))
CATALOG="https://planetarycomputer.microsoft.com/api/stac/v1"
def write_cog(a,transform,crs,path,tags):
 path.parent.mkdir(parents=True,exist_ok=True); a=np.asarray(a,dtype=np.float32); valid=np.isfinite(a); tmp=path.with_name(path.stem+"_raw.tif")
 prof={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,"dtype":"float32","crs":crs,"transform":transform,"nodata":-9999.,"compress":"deflate","tiled":True}
 try:
  with rasterio.open(tmp,"w",**prof) as d: d.write(np.where(valid,a,-9999.),1); d.update_tags(**tags)
  rio_copy(tmp,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="AVERAGE")
 finally: tmp.unlink(missing_ok=True)
 with rasterio.open(path) as d: assert d.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")=="COG" and d.count==1
def clip(asset,geom):
 with rasterio.open(asset.href) as src:
  g=transform_geom("EPSG:4326",src.crs,geom)
  a,t=mask(src,[g],crop=True,filled=False)
  return a[0],t,src.crs
def stats(a, country_pixels):
 v=np.asarray(a)[np.isfinite(a)]
 return {"valid_pixels":int(v.size),"valid_fraction_of_country_pixels":round(float(v.size/max(1,country_pixels)),4),"min_c":round(float(v.min()),2),"median_c":round(float(np.median(v)),2),"mean_c":round(float(v.mean()),2),"max_c":round(float(v.max()),2)}
def item_date(item):
 d=item.datetime
 if d is not None: return d
 raw=item.properties.get("datetime") or item.properties.get("start_datetime")
 if raw:
  return datetime.fromisoformat(raw.replace("Z","+00:00"))
 import re
 m=re.search(r"\\.A(\\d{4})(\\d{3})\\.",item.id)
 if m: return datetime.strptime(m.group(1)+m.group(2),"%Y%j").replace(tzinfo=timezone.utc)
 return datetime.min.replace(tzinfo=timezone.utc)
def main():
 payload=json.loads(BOUNDARY.read_text()); geom=unary_union([shape(f["geometry"]) for f in (payload.get("features") or [payload]) if f.get("geometry")])
 now=datetime.now(timezone.utc); start=now-timedelta(days=int(os.getenv("DAYS_BACK","45")))
 cat=Client.open(CATALOG,modifier=planetary_computer.sign_inplace)
 search=cat.search(collections=["modis-11A1-061"],intersects=mapping(geom),datetime=f"{start.date()}/{now.date()}",limit=500)
 items=list(search.items()); items.sort(key=item_date,reverse=True)
 # Keep distinct Terra and Aqua tiles; the source archive supplies the same LST/QC product family.
 max_per_platform=max(1,int(os.getenv("MAX_SCENES_PER_PLATFORM","12")))
 selected_by_kind={"terra":[],"aqua":[]}; seen=set()
 for it in items:
  iid=it.id
  platform=str(it.properties.get("platform","")).lower()
  kind="aqua" if iid.startswith("MYD11A1") or platform=="aqua" else "terra" if iid.startswith("MOD11A1") or platform=="terra" else ""
  if not kind or not {"LST_Day_1km","QC_Day"}.issubset(it.assets): continue
  key=(kind,item_date(it).strftime("%Y-%m"),iid.split(".")[2])
  if key in seen or len(selected_by_kind[kind])>=max_per_platform: continue
  seen.add(key); selected_by_kind[kind].append((it,kind))
 selected=selected_by_kind["terra"]+selected_by_kind["aqua"]
 results=[]; arrays={}
 for item,kind in selected:
  try:
   signed=planetary_computer.sign(item)
   lst,transform,crs=clip(signed.assets["LST_Day_1km"],mapping(geom))
   qc,qtransform,qcrs=clip(signed.assets["QC_Day"],mapping(geom))
   if lst.shape!=qc.shape or transform!=qtransform or crs!=qcrs: raise ValueError("LST/QC grid mismatch")
   raw=np.asarray(lst.data,dtype=np.float32); q=np.asarray(qc.data,dtype=np.uint8)
   masks=np.ma.getmaskarray(lst)|np.ma.getmaskarray(q)
   good=((q & 3)==0)&(~masks)&(raw>0)&(raw<65535)
   country_pixels=int((~np.ma.getmaskarray(lst)).sum())
   clear_fraction=float(good.sum()/max(1,country_pixels))
   celsius=np.full(raw.shape,np.nan,dtype=np.float32); celsius[good]=raw[good]*0.02-273.15
   if clear_fraction<0.05: raise ValueError(f"Only {clear_fraction:.1%} valid clear-sky coverage over country pixels")
   date=item_date(item).date().isoformat(); stem=item.id.replace("/","_")
   out=OUT/f"{kind}/{stem}_lst_day_c.tif"
   write_cog(celsius,transform,crs,out,{"source":"MODIS/061","platform":kind,"product":"daily_daytime_land_surface_temperature","units":"degree_Celsius","scale":"DN*0.02 K - 273.15","qa":"QC_Day mandatory QA bits 0-1 == 00","scene_id":item.id,"acquired":date})
   row={"scene_id":item.id,"platform":kind,"date":date,"collection":"modis-11A1-061","native_resolution_m":1000,"output":str(out.relative_to(OUT)),"stats":stats(celsius,country_pixels),"qa_good_fraction_country":round(clear_fraction,4),"crs":crs.to_string()}
   results.append(row)
   tile_match=re.search(r"\.A\d{7}\.(h\d{2}v\d{2})\.",item.id)
   tile_key=tile_match.group(1) if tile_match else item.id
   arrays.setdefault(kind,[]).append((tile_key,item_date(item),celsius,transform,crs,row))
  except Exception as e: print(f"SKIP {item.id}: {type(e).__name__}: {e}")
 pairs=[]
 terra=arrays.get("terra",[]); aqua=arrays.get("aqua",[])
 for tile_key,td,a,at,ac,ar in terra:
  candidates=[x for x in aqua if x[0]==tile_key and abs((x[1]-td).days)<=3]
  if not candidates: continue
  _,ad,b,bt,bc,br=min(candidates,key=lambda x:abs((x[1]-td).days))
  aligned=np.full(a.shape,np.nan,dtype=np.float32)
  reproject(b,aligned,src_transform=bt,src_crs=bc,dst_transform=at,dst_crs=ac,src_nodata=np.nan,dst_nodata=np.nan,resampling=Resampling.bilinear)
  ok=np.isfinite(a)&np.isfinite(aligned)
  if ok.sum()<100: continue
  delta=aligned[ok]-a[ok]
  pairs.append({"tile_key":tile_key,"date_terra":ar["date"],"date_aqua":br["date"],"date_difference_days":abs((ad-td).days),"overlap_pixels":int(ok.sum()),"aqua_minus_terra_bias_c":round(float(delta.mean()),3),"mae_c":round(float(np.abs(delta).mean()),3),"rmse_c":round(float(np.sqrt(np.mean(delta**2))),3),"comparison":"same MODIS LST variable, same tile, acquisition dates within 3 days; not accuracy truth"})
 report={"schema_version":"1.0.0","module_id":"temperature","generated_at":now.isoformat(),"status":"processed_and_compared_review_pending" if results and pairs else "processed_without_platform_comparison_review_pending" if results else "no_valid_products",
  "primary":"MODIS Terra daily daytime LST (~1 km)","backup":"MODIS Aqua daily daytime LST (~1 km), same MODIS/061 product family",
  "processed_scene_count":len(results),"platform_counts":{"terra":sum(x["platform"]=="terra" for x in results),"aqua":sum(x["platform"]=="aqua" for x in results)},
  "results":results,"same_tile_temporal_comparisons":pairs,
  "qa_policy":"QC_Day mandatory QA bits 0-1 must equal 00; fill/masked values excluded; clear-sky LST only.",
  "limitations":["Terra/Aqua overpass times differ; same-day values are not simultaneous.","Land-surface temperature is not air temperature or Darvaza flame/core temperature.","Coverage is the union of intersecting MODIS tiles and is reported per tile; no unsupported national completeness claim.","Comparison differences are retained; no averaging or automatic substitution."]}
 OUT.mkdir(parents=True,exist_ok=True); (OUT/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
 if not results: raise RuntimeError("No MODIS LST scene passed asset and QA validation")
 print(f"TEMPERATURE PASS: {len(results)} LST scenes; {len(pairs)} Terra/Aqua tile comparisons")
if __name__=="__main__": main()
