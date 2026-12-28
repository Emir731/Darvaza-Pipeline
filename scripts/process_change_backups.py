#!/usr/bin/env python3
"""Process MODIS Terra/Aqua NDVI composites and retain same-tile differences."""
from __future__ import annotations
import json, os, re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np, planetary_computer, rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.warp import transform_geom, reproject, Resampling
from rasterio.shutil import copy as rio_copy
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

BOUNDARY=Path(os.getenv("DATA_REPO","data-source"))/"geography/assets/turkmenistan-adm0.geojson"
OUT=Path(os.getenv("CHANGE_OUTPUT","build/module-backups/change-detection"))
MAX_SCENES_PER_PLATFORM=max(1,min(int(os.getenv("MAX_SCENES_PER_PLATFORM","16")),1000))
DESERTIFICATION_OUT=Path(os.getenv("DESERTIFICATION_OUTPUT",str(OUT.parent/"desertification")))
CATALOG="https://planetarycomputer.microsoft.com/api/stac/v1"
def item_date(item):
 d=item.datetime
 if d is not None: return d
 raw=item.properties.get("datetime") or item.properties.get("start_datetime")
 if raw:
  return datetime.fromisoformat(raw.replace("Z","+00:00"))
 m=re.search(r"\.A(\d{4})(\d{3})\.",item.id)
 if m: return datetime.strptime(m.group(1)+m.group(2),"%Y%j").replace(tzinfo=timezone.utc)
 raise ValueError(f"Cannot determine MODIS composite date: {item.id}")
def clip(asset,geom):
 with rasterio.open(asset.href) as src:
  g=transform_geom("EPSG:4326",src.crs,geom); a,t=mask(src,[g],crop=True,filled=False); return a[0],t,src.crs
def write_cog(a,t,crs,path,tags):
 path.parent.mkdir(parents=True,exist_ok=True); a=np.asarray(a,dtype=np.float32); valid=np.isfinite(a); tmp=path.with_name(path.stem+"_raw.tif")
 prof={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,"dtype":"float32","crs":crs,"transform":t,"nodata":-9999.,"compress":"deflate","tiled":True}
 try:
  with rasterio.open(tmp,"w",**prof) as d: d.write(np.where(valid,a,-9999.),1); d.update_tags(**tags)
  rio_copy(tmp,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="AVERAGE")
 finally: tmp.unlink(missing_ok=True)
 with rasterio.open(path) as d: assert d.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")=="COG"
def read_cached_scene(path):
 sidecar=path.with_suffix(".json")
 if not path.is_file() or not sidecar.is_file(): return None
 try:
  with rasterio.open(path) as src:
   if src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")!="COG": return None
   values=src.read(1).astype(np.float32)
   if src.nodata is not None: values[values==src.nodata]=np.nan
   row=json.loads(sidecar.read_text(encoding="utf-8"))
   if row.get("output") is None or row.get("scene_id") is None: return None
   return values,src.transform,src.crs,row
 except Exception:
  return None

def main():
 p=json.loads(BOUNDARY.read_text()); geom=unary_union([shape(f["geometry"]) for f in (p.get("features") or [p]) if f.get("geometry")])
 now=datetime.now(timezone.utc); start=now-timedelta(days=int(os.getenv("DAYS_BACK","120")))
 cat=Client.open(CATALOG,modifier=planetary_computer.sign_inplace)
 search=cat.search(collections=["modis-13Q1-061"],intersects=mapping(geom),datetime=f"{start.date()}/{now.date()}",limit=600)
 items=list(search.items()); items.sort(key=item_date,reverse=True)
 selected=[]; seen=set(); uncached_counts={"terra":0,"aqua":0}
 for it in items:
  iid=it.id; platform=str(it.properties.get("platform","")).lower()
  kind="aqua" if iid.startswith("MYD13Q1") or platform=="aqua" else "terra" if iid.startswith("MOD13Q1") or platform=="terra" else ""
  if not kind or not {"250m_16_days_NDVI","250m_16_days_pixel_reliability"}.issubset(it.assets): continue
  tile_match=re.search(r"\\.A\\d{7}\\.(h\\d{2}v\\d{2})\\.",iid)
  tile_key=tile_match.group(1) if tile_match else iid
  key=(kind,item_date(it).strftime("%Y-%m"),tile_key)
  if key in seen: continue
  seen.add(key)
  # Keep verified scenes in the report, but cap only new scenes per run.
  # Subsequent runs therefore advance through the archive instead of selecting
  # the same cached newest scenes and stalling.
  stem=iid.replace("/","_"); scene_out=OUT/f"{kind}/{stem}_ndvi.tif"
  has_checkpoint=scene_out.is_file() and scene_out.with_suffix(".json").is_file()
  if not has_checkpoint:
   if uncached_counts[kind]>=MAX_SCENES_PER_PLATFORM: continue
   uncached_counts[kind]+=1
  selected.append((it,kind))
 print("NDVI batch: "+json.dumps({"new_scene_limits":MAX_SCENES_PER_PLATFORM,"new_scenes_selected":uncached_counts,"selected_total":len(selected)},sort_keys=True))
 results=[]; arrays={}
 for item,kind in selected:
  stem=item.id.replace("/","_"); out=OUT/f"{kind}/{stem}_ndvi.tif"
  cached=read_cached_scene(out)
  if cached is not None:
   values,transform,crs,row=cached
   results.append(row)
   tile_match=re.search(r"\.A\d{7}\.(h\d{2}v\d{2})\.",item.id)
   tile_key=tile_match.group(1) if tile_match else item.id
   arrays.setdefault(kind,[]).append((tile_key,item_date(item),values,transform,crs,row))
   print(f"RESUME {item.id}: verified COG and per-scene checkpoint")
   continue
  out.unlink(missing_ok=True); out.with_suffix(".json").unlink(missing_ok=True)
  try:
   si=planetary_computer.sign(item); ndvi,transform,crs=clip(si.assets["250m_16_days_NDVI"],mapping(geom)); qa,qt,qc=clip(si.assets["250m_16_days_pixel_reliability"],mapping(geom))
   if ndvi.shape!=qa.shape or transform!=qt or crs!=qc: raise ValueError("NDVI/QA grids differ")
   raw=np.asarray(ndvi.data,dtype=np.float32); q=np.asarray(qa.data,dtype=np.int16)
   mask=np.ma.getmaskarray(ndvi)|np.ma.getmaskarray(qa)
   good=(q==0)&(~mask)&(raw>-2000)&(raw<=10000)
   values=np.full(raw.shape,np.nan,dtype=np.float32); values[good]=raw[good]*0.0001
   country_pixels=int((~mask).sum())
   reliable_fraction=float(good.sum()/country_pixels) if country_pixels else 0.0
   if reliable_fraction<0.03: raise ValueError(f"Only {reliable_fraction:.1%} reliable pixels inside country geometry")
   write_cog(values,transform,crs,out,{"source":"MODIS/061","platform":kind,"product":"16_day_NDVI","units":"unitless","scale":"DN*0.0001","qa":"pixel_reliability == 0 (good data)","scene_id":item.id,"composite_date":item_date(item).date().isoformat()})
   row={"scene_id":item.id,"platform":kind,"date":item_date(item).date().isoformat(),"collection":"modis-13Q1-061","native_resolution_m":250,"output":str(out.relative_to(OUT)),"valid_pixels":int(good.sum()),"valid_fraction":round(reliable_fraction,4),"median_ndvi":round(float(np.nanmedian(values)),4),"crs":crs.to_string()}
   out.with_suffix(".json").write_text(json.dumps(row,ensure_ascii=False)+"\n",encoding="utf-8")
   results.append(row); tile_match=re.search(r"\.A\d{7}\.(h\d{2}v\d{2})\.",item.id)
   tile_key=tile_match.group(1) if tile_match else item.id
   arrays.setdefault(kind,[]).append((tile_key,item_date(item),values,transform,crs,row))
  except Exception as e: print(f"SKIP {item.id}: {type(e).__name__}: {e}")
 pairs=[]
 terra=arrays.get("terra",[]); aqua=arrays.get("aqua",[])
 for tile_key,td,ta,ttrans,tcrs,tr in terra:
  candidates=[x for x in aqua if x[0]==tile_key and abs((x[1]-td).days)<=16]
  if not candidates: continue
  _,ad,ab,atrans,acrs,ar=min(candidates,key=lambda x:abs((x[1]-td).days))
  aligned=np.full(ta.shape,np.nan,dtype=np.float32)
  reproject(ab,aligned,src_transform=atrans,src_crs=acrs,dst_transform=ttrans,dst_crs=tcrs,src_nodata=np.nan,dst_nodata=np.nan,resampling=Resampling.bilinear)
  ok=np.isfinite(ta)&np.isfinite(aligned)
  if ok.sum()<100: continue
  delta=aligned[ok]-ta[ok]
  pairs.append({"tile_key":tile_key,"terra_date":tr["date"],"aqua_date":ar["date"],"date_difference_days":abs((ad-td).days),"overlap_pixels":int(ok.sum()),"aqua_minus_terra_bias":round(float(delta.mean()),5),"mae":round(float(np.abs(delta).mean()),5),"rmse":round(float(np.sqrt(np.mean(delta**2))),5),"median_abs_difference":round(float(np.median(np.abs(delta))),5)})
 report={"schema_version":"1.0.0","module_id":"change-detection","generated_at":now.isoformat(),"status":"processed_and_compared_review_pending" if results and pairs else "processed_without_platform_comparison_review_pending" if results else "no_valid_products",
  "primary":"MODIS Terra MOD13Q1 16-day NDVI (250 m)","backup":"MODIS Aqua MYD13Q1 16-day NDVI (250 m), same product family",
  "processed_composites":len(results),"platform_counts":{"terra":sum(x["platform"]=="terra" for x in results),"aqua":sum(x["platform"]=="aqua" for x in results)},
  "results":results,"same_tile_comparisons":pairs,
  "qa_policy":"Only pixel_reliability == 0 accepted; fill/masked values excluded; each sensor's acquisition/composite metadata retained.",
  "limitations":["Terra and Aqua overpass times differ; composite pixels may represent different observations within the 16-day window.","NDVI differences are vegetation-index screening signals, not proof of land degradation or physical change.","No automatic averaging, substitution or categorical change classification is applied.","This MODIS stream does not replace separate Landsat/Sentinel-2 high-resolution scene analysis."]}
 OUT.mkdir(parents=True,exist_ok=True); (OUT/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
 # The desertification module reuses the same measured NDVI observations, but
 # keeps its own interpretation and explicit cross-platform limitations.
 DESERTIFICATION_OUT.mkdir(parents=True,exist_ok=True)
 desertification={
  "schema_version":"1.0.0","module_id":"desertification","generated_at":now.isoformat(),
  "status":report["status"],
  "primary":{"id":"MODIS_MOD13Q1_TERRA","product":"Terra 16-day NDVI","native_resolution_m":250},
  "backup":{"id":"MODIS_MYD13Q1_AQUA","product":"Aqua 16-day NDVI","native_resolution_m":250,
            "relationship":"same MODIS instrument family; separate satellite platform, not an independent sensor"},
  "processed_composites":len(results),"platform_counts":report["platform_counts"],
  "results":[{**x,"output":"../change-detection/"+x["output"]} for x in results],
  "same_tile_comparisons":pairs,
  "source_files_shared_with":"change-detection",
  "comparison_policy":"Terra/Aqua NDVI is compared only on the same MODIS tile when composite dates differ by no more than 16 days. If no pair meets that rule, the temporal comparison remains unresolved; no wider date window is silently substituted.",
  "interpretation_limits":["NDVI is a vegetation-condition indicator, not a direct measurement of desertification.",
                          "A declining NDVI signal alone does not establish land degradation; rainfall, seasonality, irrigation and land management can affect it.",
                          "Terra and Aqua share the MODIS instrument family; this is a cross-platform check, not independent-sensor validation.",
                          "No source is averaged, fused or automatically substituted."]
 }
 (DESERTIFICATION_OUT/"report.json").write_text(json.dumps(desertification,indent=2,ensure_ascii=False)+"\n")
 if not results: raise RuntimeError("No MODIS NDVI composites passed the QA gate")
 print(f"CHANGE PASS: {len(results)} MODIS NDVI composites; {len(pairs)} same-tile Terra/Aqua comparisons")
if __name__=="__main__": main()
