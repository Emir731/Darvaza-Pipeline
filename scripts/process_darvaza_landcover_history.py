#!/usr/bin/env python3
"""Retrieve annual 10 m IO LULC maps for Darvaza and build same-product class-transition layers."""
from __future__ import annotations
import json,math,os
from datetime import datetime,timezone
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.warp import reproject,Resampling
from rasterio.shutil import copy as rio_copy
from rasterio.transform import from_origin, array_bounds
from rasterio.windows import Window, transform as window_transform
from rasterio.warp import transform_bounds
from pyproj import Transformer
from shapely.geometry import box,mapping

ROOT=Path(__file__).resolve().parents[1]
CFG=json.loads((ROOT/"config/darvaza-aoi.json").read_text())
BBOX=CFG["bbox_wgs84"];AOI=box(*BBOX)
CATALOG="https://planetarycomputer.microsoft.com/api/stac/v1"
OUT=Path(os.getenv("LANDCOVER_HISTORY_OUTPUT","build/module-backups/darvaza/change"))
YEARS=range(2017,2023)
CRS="EPSG:32640";RES=10.0
PC=Transformer.from_crs("EPSG:4326",CRS,always_xy=True)
left,bottom=PC.transform(BBOX[0],BBOX[1]);right,top=PC.transform(BBOX[2],BBOX[3])
left=math.floor(left/RES)*RES;top=math.ceil(top/RES)*RES
width=int(math.ceil((right-left)/RES));height=int(math.ceil((top-bottom)/RES))
TRANSFORM=from_origin(left,top,RES,RES)
CENTER_X,CENTER_Y=PC.transform(58.43933,40.25258)

def write_cog(values,path,tags,nodata=255,dtype="uint8"):
    path.parent.mkdir(parents=True,exist_ok=True)
    raw=path.with_name(path.stem+"_raw.tif")
    profile={"driver":"GTiff","height":values.shape[0],"width":values.shape[1],"count":1,
             "dtype":dtype,"crs":CRS,"transform":TRANSFORM,"nodata":nodata,
             "compress":"deflate","tiled":True}
    try:
        with rasterio.open(raw,"w",**profile) as ds:
            ds.write(values.astype(dtype),1)
            ds.update_tags(**{str(k):str(v) for k,v in tags.items()})
        rio_copy(raw,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="NEAREST")
    finally: raw.unlink(missing_ok=True)
    with rasterio.open(path) as ds:
        if ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")!="COG": raise RuntimeError(f"Not a COG: {path}")

def download_year(catalog,year):
    start=f"{year}-01-01";end=f"{year}-12-31"
    search=catalog.search(collections=["io-lulc-annual-v02"],intersects=mapping(AOI),
                          datetime=f"{start}/{end}",limit=100)
    items=sorted(search.items(),key=lambda x:x.id)
    if not items: raise RuntimeError(f"IO LULC returned no items for {year}")
    mosaic=np.zeros((height,width),dtype=np.uint8);used=[]
    for item in items:
        signed=planetary_computer.sign(item)
        asset=next((signed.assets[k] for k in ("data","classification","map") if k in signed.assets),None)
        if asset is None: raise RuntimeError(f"{item.id} has no class raster asset")
        temp=np.zeros((height,width),dtype=np.uint8)
        with rasterio.open(asset.href) as src:
            if src.crs is None: raise RuntimeError(f"{item.id} raster has no CRS")
            reproject(source=rasterio.band(src,1),destination=temp,
                      src_transform=src.transform,src_crs=src.crs,src_nodata=0,
                      dst_transform=TRANSFORM,dst_crs=CRS,dst_nodata=0,
                      resampling=Resampling.nearest)
        fill=(mosaic==0)&(temp>0)
        mosaic[fill]=temp[fill]
        used.append(item.id)
    valid=(mosaic>0)&(mosaic!=10)
    if int(valid.sum())<100: raise RuntimeError(f"{year}: only {int(valid.sum())} valid land-cover pixels")
    path=OUT/f"io-lulc-{year}.tif"
    write_cog(mosaic,path,{"source":"Impact Observatory IO LULC annual v02",
       "collection":"io-lulc-annual-v02","year":year,"native_resolution_m":10,
       "class_10":"cloud/no-information excluded from change comparisons",
       "source_items":";".join(used),"scientific_status":"exploratory_classification"})
    return {"year":year,"path":path,"array":mosaic,"valid":valid,"items":used,
            "valid_pixels":int(valid.sum())}

def preview_change(delta,valid,path,before_year,after_year):
    radius=int(1500/RES);col=int((CENTER_X-TRANSFORM.c)/TRANSFORM.a);row=int((CENTER_Y-TRANSFORM.f)/TRANSFORM.e)
    c0=max(0,col-radius);c1=min(width,col+radius);r0=max(0,row-radius);r1=min(height,row+radius)
    view=delta[r0:r1,c0:c1];mask=valid[r0:r1,c0:c1]
    if not mask.any(): raise RuntimeError("No valid pixels for land-cover comparison preview")
    rgba=np.zeros((*view.shape,4),dtype=np.uint8)
    rgba[mask & (view==1)]=[225,75,45,230]
    rgba[mask & (view==0)]=[40,115,190,45]
    plt.imsave(path,rgba)
    cropped_transform=window_transform(Window(c0,r0,c1-c0,r1-r0),TRANSFORM)
    west,south,east,north=array_bounds(view.shape[0],view.shape[1],cropped_transform)
    bounds=transform_bounds(CRS,"EPSG:4326",west,south,east,north,densify_pts=21)
    return [float(bounds[0]),float(bounds[1]),float(bounds[2]),float(bounds[3])]


def preview_classes(values,valid,path):
    radius=int(1500/RES)
    col=int((CENTER_X-TRANSFORM.c)/TRANSFORM.a)
    row=int((CENTER_Y-TRANSFORM.f)/TRANSFORM.e)
    c0=max(0,col-radius);c1=min(width,col+radius)
    r0=max(0,row-radius);r1=min(height,row+radius)
    view=values[r0:r1,c0:c1]
    mask=valid[r0:r1,c0:c1]
    if not mask.any(): raise RuntimeError("No common valid pixels for annual land-cover source preview")
    rgba=matplotlib.colormaps["tab20"](np.clip(view.astype(np.float32)/11.0,0.0,1.0))
    rgba[...,3]=np.where(mask,0.92,0.0)
    plt.imsave(path,rgba)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    catalog=Client.open(CATALOG,modifier=planetary_computer.sign_inplace)
    years=[];failures=[]
    for year in YEARS:
        try:
            row=download_year(catalog,year);years.append(row)
            print(f"IO LULC {year}: {len(row['items'])} source tiles, {row['valid_pixels']} valid pixels",flush=True)
        except Exception as exc:
            failures.append({"year":year,"error":f"{type(exc).__name__}: {str(exc)[:300]}"})
            print(f"IO LULC {year} failed: {type(exc).__name__}: {exc}",flush=True)
    pairs=[]
    for before,after in zip(years,years[1:]):
        valid=before["valid"]&after["valid"]
        if valid.mean()*100<20: continue
        changed=(before["array"]!=after["array"])&valid
        delta=np.zeros(before["array"].shape,dtype=np.uint8);delta[changed]=1;delta[~valid]=255
        stem=f"io_lulc_{before['year']}_{after['year']}"
        cog=OUT/(stem+"_class-change.tif");png=OUT/(stem+"_class-change.png")
        write_cog(delta,cog,{"product":"LAND_COVER_CLASS_TRANSITION","before_year":before["year"],
          "after_year":after["year"],"units":"binary_class_change","valid_pixel_pct":round(float(valid.mean()*100),2),
          "scientific_status":"exploratory_classification_change_not_ground_truth"})
        preview_bounds=preview_change(delta,valid,png,before["year"],after["year"])
        before_png=OUT/(stem+"_before.png");after_png=OUT/(stem+"_after.png")
        preview_classes(before["array"],valid,before_png)
        preview_classes(after["array"],valid,after_png)
        vals=before["array"][valid].astype(int);next_vals=after["array"][valid].astype(int)
        transitions={}
        for a,b in zip(vals.tolist(),next_vals.tolist()):
            if a!=b:
                key=f"{a}->{b}";transitions[key]=transitions.get(key,0)+1
        changed_count=int(changed.sum());valid_count=int(valid.sum())
        pairs.append({"id":stem,"product":"landcover","label":"Annual land-cover class transition",
          "source_id":"io-lulc-annual-v02","before_scene_id":f"IO-LULC-{before['year']}",
          "after_scene_id":f"IO-LULC-{after['year']}",
          "before_date":f"{before['year']}-01-01","after_date":f"{after['year']}-01-01",
          "before_acquired_at":f"{before['year']}-01-01T00:00:00Z",
          "after_acquired_at":f"{after['year']}-01-01T00:00:00Z",
          "resolution_m":RES,"crs":CRS,"common_valid_pixel_pct":round(float(valid.mean()*100),2),
          "preview_bounds_wgs84":preview_bounds,
          "mean_delta":round(changed_count/max(1,valid_count)*100,3),"units":"% of common valid pixels changed",
          "changed_pixels":changed_count,"common_valid_pixels":valid_count,
          "changed_area_km2":round(changed_count*RES*RES/1e6,4),
          "class_transitions":dict(sorted(transitions.items(),key=lambda x:-x[1])[:30]),
          "files":{"delta":cog.name},"preview":png.name,
          "before_preview":before_png.name,"after_preview":after_png.name,
          "scientific_status":"exploratory_classification_change_not_ground_truth",
          "spatial_extent":"Darvaza AOI; 10 m IO LULC annual classification"})
    report={"generated_at":datetime.now(timezone.utc).isoformat(),"collection":"io-lulc-annual-v02",
      "years_processed":[{"year":x["year"],"item_count":len(x["items"]),"valid_pixels":x["valid_pixels"]} for x in years],
      "pair_count":len(pairs),"pairs":pairs,"failures":failures,
      "limitations":["Annual 10 m maps are model classifications derived from Sentinel-2, not field-verified land-cover truth.",
        "Class transitions can include classifier instability; clouds/no-information are excluded.",
        "Only common valid pixels are compared; the percentage changed is not a verified physical land-cover change.",
        "No class transition is interpreted as crater growth or fire activity."]}
    (OUT/"landcover-history-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({"years":len(years),"pairs":len(pairs),"failures":failures},indent=2))
    if not years: raise RuntimeError("No annual IO LULC year passed source and coverage QA")
if __name__=="__main__": main()
