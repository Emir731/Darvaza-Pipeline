#!/usr/bin/env python3
"""Create cloud-masked Sentinel-2 L2A NDVI COGs for the Darvaza AOI."""
from __future__ import annotations
import json, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np, planetary_computer, rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.warp import transform_geom, reproject, Resampling
from rasterio.shutil import copy as rio_copy
from shapely.geometry import box, mapping
CFG=json.loads((Path(__file__).resolve().parents[1]/"config/darvaza-aoi.json").read_text())
BBOX=CFG["bbox_wgs84"]; AOI=mapping(box(*BBOX)); OUT=Path(os.getenv("S2_OUTPUT","build/module-backups/darvaza/sentinel2"))
def read(asset,geom):
 with rasterio.open(asset.href) as src:
  g=transform_geom("EPSG:4326",src.crs,geom); a,t=mask(src,[g],crop=True,filled=False); return a[0],t,src.crs
def write_cog(a,t,crs,path,tags):
 path.parent.mkdir(parents=True,exist_ok=True); a=np.asarray(a,dtype=np.float32); valid=np.isfinite(a); tmp=path.with_name(path.stem+"_raw.tif")
 prof={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,"dtype":"float32","crs":crs,"transform":t,"nodata":-9999.,"compress":"deflate","tiled":True}
 try:
  with rasterio.open(tmp,"w",**prof) as d: d.write(np.where(valid,a,-9999.),1); d.update_tags(**tags)
  rio_copy(tmp,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="AVERAGE")
 finally: tmp.unlink(missing_ok=True)
 with rasterio.open(path) as d: assert d.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")=="COG" and d.count==1
def main():
 now=datetime.now(timezone.utc); start=now-timedelta(days=int(os.getenv("DAYS_BACK","730")))
 cat=Client.open("https://planetarycomputer.microsoft.com/api/stac/v1",modifier=planetary_computer.sign_inplace)
 search=cat.search(collections=["sentinel-2-l2a"],bbox=BBOX,datetime=f"{start.date()}/{now.date()}",query={"eo:cloud_cover":{"lt":60}},limit=300)
 items=sorted(search.items(),key=lambda x:x.datetime or datetime.min.replace(tzinfo=timezone.utc),reverse=True)
 results=[]; failures=[]
 for item in items[:int(os.getenv("MAX_SCENES","20"))]:
  try:
   si=planetary_computer.sign(item)
   for key in ("B08","B04","SCL"):
    if key not in si.assets: raise ValueError(f"Missing Sentinel-2 asset {key}")
   nir,nt,nc=read(si.assets["B08"],AOI); red,rt,rc=read(si.assets["B04"],AOI); scl,st,sc=read(si.assets["SCL"],AOI)
   if nir.shape!=red.shape or nt!=rt or nc!=rc: raise ValueError("B08/B04 10 m grids differ")
   scl10=np.zeros(nir.shape,dtype=np.uint8)
   reproject(np.asarray(scl.data,dtype=np.uint8),scl10,src_transform=st,src_crs=sc,dst_transform=nt,dst_crs=nc,resampling=Resampling.nearest)
   scl_valid=np.zeros(nir.shape,dtype=bool)
   scl_valid_masked=np.ma.getmaskarray(scl)
   # Mask cloud/shadow/cirrus/snow/unclassified; accept vegetation and bare soil only.
   classes=np.isin(scl10,[4,5])
   redv=np.asarray(red.data,dtype=np.float32); nirv=np.asarray(nir.data,dtype=np.float32)
   mask=(np.ma.getmaskarray(nir)|np.ma.getmaskarray(red)|~classes|~np.isfinite(redv)|~np.isfinite(nirv)|(redv<=0)|(nirv<=0))
   den=nirv+redv; valid=(~mask)&(np.abs(den)>1e-6)
   ndvi=np.full(nir.shape,np.nan,dtype=np.float32); ndvi[valid]=(nirv[valid]-redv[valid])/den[valid]
   if valid.mean()<0.05: raise ValueError(f"Only {valid.mean():.1%} cloud-free land pixels")
   date=item.datetime.date().isoformat(); stem=item.id.replace("/","_")
   out=OUT/f"{stem}_ndvi.tif"
   write_cog(ndvi,nt,nc,out,{"source":"Sentinel-2 L2A","collection":"sentinel-2-l2a","scene_id":item.id,"acquired":date,"product":"NDVI","units":"unitless","bands":"B08,B04","qa":"SCL classes 4 and 5 only; cloud/shadow/cirrus/snow/water excluded","cloud_cover_pct":str(item.properties.get("eo:cloud_cover")),"scientific_status":"exploratory_not_independently_validated"})
   # Preserve actual Level-2A surface-reflectance bands, not only derived indices.
   red_sr=np.full(redv.shape,np.nan,dtype=np.float32)
   nir_sr=np.full(nirv.shape,np.nan,dtype=np.float32)
   red_sr[valid]=redv[valid]/10000.0
   nir_sr[valid]=nirv[valid]/10000.0
   red_sr_out=OUT/f"{stem}_B04_surface_reflectance.tif"
   nir_sr_out=OUT/f"{stem}_B08_surface_reflectance.tif"
   common_tags={"source":"Sentinel-2 L2A","collection":"sentinel-2-l2a","scene_id":item.id,"acquired":date,"units":"surface_reflectance_fraction","scale_factor":"0.0001","qa":"SCL classes 4 and 5 only","scientific_status":"exploratory_not_independently_validated"}
   write_cog(red_sr,nt,nc,red_sr_out,{**common_tags,"product":"B04_RED_SURFACE_REFLECTANCE"})
   write_cog(nir_sr,nt,nc,nir_sr_out,{**common_tags,"product":"B08_NIR_SURFACE_REFLECTANCE"})
   v=ndvi[valid]
   results.append({"scene_id":item.id,"date":date,"acquired_at":item.datetime.isoformat().replace("+00:00","Z") if item.datetime else date,"platform":item.properties.get("platform"),"cloud_cover_pct":item.properties.get("eo:cloud_cover"),"native_resolution_m":10,"crs":nc.to_string(),"valid_pixels":int(valid.sum()),"valid_fraction":round(float(valid.mean()),4),"median_ndvi":round(float(np.median(v)),4),"p10_ndvi":round(float(np.percentile(v,10)),4),"p90_ndvi":round(float(np.percentile(v,90)),4),"cog":str(out.relative_to(OUT)),"surface_reflectance":{"B04_red_cog":str(red_sr_out.relative_to(OUT)),"B08_nir_cog":str(nir_sr_out.relative_to(OUT)),"valid_pixels":int(valid.sum()),"scale_factor":0.0001}})
  except Exception as e:
   failures.append({"scene_id":item.id,"error":f"{type(e).__name__}: {str(e)[:240]}"})
   print(f"SKIP {item.id}: {type(e).__name__}: {e}")
 report={"schema_version":"1.0.0","module_id":"darvaza","source_id":"SENTINEL2_L2A","generated_at":now.isoformat(),"aoi":CFG["name"],"method":"Sentinel-2 L2A surface reflectance; NDVI=(B08-B04)/(B08+B04); SCL 4/5 land-only mask; native 10m COG outputs","processed_count":len(results),"failed_count":len(failures),"results":results,"failures":failures,"limitations":["SCL masking excludes cloud, shadow, cirrus, snow and water classes; residual atmospheric/BRDF effects remain.","NDVI is a vegetation condition index, not crater temperature, gas flux or crater-rim displacement.","Scene footprints are local AOI coverage, not national coverage.","Products remain exploratory and are not fused with Landsat or Sentinel-1."]}
 OUT.mkdir(parents=True,exist_ok=True); (OUT/"sentinel2-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
 if not results: raise RuntimeError("No Sentinel-2 AOI scene passed the cloud/valid-pixel gate")
 print(f"SENTINEL-2 PASS: {len(results)} scenes, {len(failures)} skipped")
if __name__=="__main__": main()
