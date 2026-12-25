#!/usr/bin/env python3
"""Build co-registered, same-variable temporal change products for Darvaza S2/S1 archives."""
from __future__ import annotations
import json, os, re
from datetime import datetime
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.shutil import copy as rio_copy
from pyproj import Transformer

ROOT=Path("build/module-backups/darvaza")
OUT=ROOT/"change"
MIN_GAP_DAYS=int(os.getenv("PAIR_MIN_GAP_DAYS","30"))
MIN_VALID_PCT=float(os.getenv("PAIR_MIN_VALID_PCT","20"))
MAX_PAIRS=int(os.getenv("PAIR_MAX_PAIRS","250"))

def read(path):
    with rasterio.open(path) as ds:
        if ds.crs is None: raise ValueError(f"Missing CRS: {path}")
        a=ds.read(1,masked=True)
        v=np.asarray(a.filled(np.nan),dtype=np.float32)
        valid=(~np.ma.getmaskarray(a)) & np.isfinite(v)
        return v,valid,ds.transform,ds.crs,ds.bounds,ds.res

def align_pair(before_path,after_path):
    b,bv,bt,bc,bb,br=read(before_path)
    a,av,at,ac,ab,ar=read(after_path)
    # Keep the before raster's native grid; reproject the after raster to it.
    aligned=np.full(b.shape,np.nan,dtype=np.float32)
    reproject(a,aligned,src_transform=at,src_crs=ac,dst_transform=bt,dst_crs=bc,
              src_nodata=np.nan,dst_nodata=np.nan,resampling=Resampling.bilinear)
    valid=bv & np.isfinite(aligned)
    if valid.mean()*100 < MIN_VALID_PCT:
        raise ValueError(f"Common valid coverage {valid.mean()*100:.2f}% below {MIN_VALID_PCT}%")
    return b,aligned,aligned-b,valid,bt,bc,br

def write_cog(values,valid,transform,crs,path,tags):
    path.parent.mkdir(parents=True,exist_ok=True)
    raw=path.with_name(path.stem+"_raw.tif")
    profile={"driver":"GTiff","height":values.shape[0],"width":values.shape[1],"count":1,
             "dtype":"float32","crs":crs,"transform":transform,"nodata":-9999.0,
             "compress":"deflate","tiled":True}
    try:
        with rasterio.open(raw,"w",**profile) as ds:
            ds.write(np.where(valid,values,-9999.0).astype("float32"),1)
            ds.update_tags(**{str(k):str(v) for k,v in tags.items()})
        rio_copy(raw,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="AVERAGE")
    finally: raw.unlink(missing_ok=True)
    with rasterio.open(path) as ds:
        if ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")!="COG": raise RuntimeError(f"Not COG: {path}")

def preview(delta,valid,path,title,units,transform,crs):
    # The browser places previews over a 3 km square centred on Darvaza.
    # Crop the preview to that exact extent; retain the full-AOI COG separately.
    x,y=Transformer.from_crs("EPSG:4326",crs,always_xy=True).transform(58.43933,40.25258)
    col=int((x-transform.c)/transform.a); row=int((y-transform.f)/transform.e)
    radius=max(1,int(np.ceil(1500.0/abs(transform.a))))
    c0=max(0,col-radius);c1=min(delta.shape[1],col+radius)
    r0=max(0,row-radius);r1=min(delta.shape[0],row+radius)
    view=delta[r0:r1,c0:c1];mask=valid[r0:r1,c0:c1]
    if not mask.any(): view=delta;mask=valid
    fig,ax=plt.subplots(figsize=(6,5),dpi=140)
    image=ax.imshow(np.ma.masked_where(~mask,view),cmap="RdBu_r")
    ax.set_title(title); ax.set_axis_off()
    fig.colorbar(image,ax=ax,fraction=.046,pad=.03,label=units)
    fig.tight_layout(); fig.savefig(path,bbox_inches="tight"); plt.close(fig)

def entries():
    out=[]
    s2=ROOT/"sentinel2/sentinel2-report.json"
    if s2.is_file():
        report=json.loads(s2.read_text())
        for row in report.get("results",[]):
            stamp=row.get("acquired_at") or row.get("date")
            if not stamp: continue
            products={}
            if row.get("cog"): products["ndvi"]={"path":ROOT/"sentinel2"/row["cog"],"units":"index","label":"Sentinel-2 NDVI"}
            sr=row.get("surface_reflectance") or {}
            for key,label in (("B04_red_cog","Red-band reflectance"),("B08_nir_cog","NIR-band reflectance")):
                if sr.get(key): products["reflectance_"+("red" if key.startswith("B04") else "nir")]={"path":ROOT/"sentinel2"/sr[key],"units":"reflectance fraction","label":label}
            out.append({"sensor":"sentinel-2-l2a","scene_id":row["scene_id"],"acquired_at":stamp,"group":"same_s2_archive","products":products})
    landsat=ROOT/"landsat/processing-report.json"
    if landsat.is_file():
        report=json.loads(landsat.read_text())
        for row in report.get("results",[]):
            products={}
            for key,p in (row.get("products") or {}).items():
                if p.get("cog") and key in {"ndvi","ndmi","mndwi","lst"}:
                    products[key]={"path":ROOT/"landsat"/p["cog"],"units":p.get("units","index" if key!="lst" else "°C"),
                                   "label":p.get("label",key.upper())}
            if products:
                out.append({"sensor":"landsat-c2-l2","scene_id":row["scene_id"],"acquired_at":row["acquired_at"],
                            "group":"same_landsat_aoi","products":products})
    s1=ROOT/"sentinel1/sentinel1-rtc-report.json"
    if s1.is_file():
        report=json.loads(s1.read_text())
        for row in report.get("results",[]):
            products={}
            for key,p in (row.get("products") or {}).items():
                map_key={"vv_db":"vv","vh_db":"vh","vh_vv_ratio_db":"backscatter"}.get(key)
                if map_key and p.get("cog"):
                    products[map_key]={"path":ROOT/"sentinel1"/p["cog"],"units":"dB","label":"Sentinel-1 "+key}
            orbit=str(row.get("relative_orbit") or "unknown")
            direction=str(row.get("orbit_state") or "unknown")
            out.append({"sensor":"sentinel-1-rtc","scene_id":row["scene_id"],"acquired_at":row["acquired_at"],"group":orbit+"_"+direction,"products":products})
    return sorted(out,key=lambda x:x["acquired_at"])

def matched_date_pairs(scenes):
    from collections import defaultdict
    buckets=defaultdict(list)
    for row in scenes:
        dt=datetime.fromisoformat(row["acquired_at"].replace("Z","+00:00"))
        key=(dt.month,dt.day,dt.hour)
        buckets[("year",*key)].append(row)
        key=(dt.year,dt.day,dt.hour)
        buckets[("month",*key)].append(row)
        key=(dt.year,dt.month,dt.hour)
        buckets[("day",*key)].append(row)
        key=(dt.year,dt.month,dt.day)
        buckets[("hour",*key)].append(row)
    selected={}
    for rows in buckets.values():
        rows.sort(key=lambda x:x["acquired_at"])
        for before,after in zip(rows,rows[1:]):
            key=(before["scene_id"],after["scene_id"])
            selected[key]=(before,after)
    return sorted(selected.values(),key=lambda pair:(pair[0]["acquired_at"],pair[1]["acquired_at"]))

def build():
    OUT.mkdir(parents=True,exist_ok=True)
    rows=entries(); grouped={}
    for row in rows: grouped.setdefault((row["sensor"],row["group"]),[]).append(row)
    pairs=[]; skipped=[]
    for (sensor,group),scenes in grouped.items():
        scenes.sort(key=lambda x:x["acquired_at"])
        for before,after in matched_date_pairs(scenes):
            bd=datetime.fromisoformat(before["acquired_at"].replace("Z","+00:00"))
            ad=datetime.fromisoformat(after["acquired_at"].replace("Z","+00:00"))
            gap=(ad-bd).total_seconds()/86400
            if gap<=0: continue
            for product in sorted(set(before["products"]) & set(after["products"])):
                bp=before["products"][product]["path"]; ap=after["products"][product]["path"]
                if not bp.is_file() or not ap.is_file():
                    skipped.append({"sensor":sensor,"product":product,"before":before["scene_id"],"after":after["scene_id"],"reason":"source COG missing"}); continue
                try:
                    b,a,d,valid,tr,crs,res=align_pair(bp,ap)
                    stem=re.sub(r"[^A-Za-z0-9._-]+","_",f"{sensor}_{product}_{bd.strftime('%Y%m%dT%H%M%S')}_{ad.strftime('%Y%m%dT%H%M%S')}")
                    cog=OUT/f"{stem}_delta.tif"; png=OUT/f"{stem}_delta.png"
                    tags={"product":product,"sensor":sensor,"units":before["products"][product]["units"],
                          "before_scene_id":before["scene_id"],"after_scene_id":after["scene_id"],
                          "before_acquired_at":before["acquired_at"],"after_acquired_at":after["acquired_at"],
                          "common_valid_pixel_pct":round(float(valid.mean()*100),2),
                          "scientific_status":"exploratory_not_independently_validated",
                          "interpretation":"Same-variable, co-registered pixel difference; not independent ground truth."}
                    write_cog(d,valid,tr,crs,cog,tags)
                    preview(d,valid,png,f"{before['products'][product]['label']} · after − before",before["products"][product]["units"],tr,crs)
                    pairs.append({"id":stem,"product":product,"label":before["products"][product]["label"],
                      "source_id":sensor,"before_scene_id":before["scene_id"],"after_scene_id":after["scene_id"],
                      "before_date":bd.date().isoformat(),"after_date":ad.date().isoformat(),
                      "before_acquired_at":before["acquired_at"],"after_acquired_at":after["acquired_at"],
                      "temporal_gap_days":round(gap,3),"crs":crs.to_string(),"resolution_m":float(max(res)),"units":before["products"][product]["units"],
                      "common_valid_pixel_pct":round(float(valid.mean()*100),2),
                      "mean_delta":round(float(np.nanmean(d[valid])),6),
                      "median_delta":round(float(np.nanmedian(d[valid])),6),
                      "positive_change_pct":round(float((d[valid]>0).mean()*100),2),
                      "negative_change_pct":round(float((d[valid]<0).mean()*100),2),
                      "files":{"delta":cog.name},"preview":png.name,
                      "assets":{},"scientific_status":"exploratory_not_independently_validated"})
                except Exception as exc:
                    skipped.append({"sensor":sensor,"product":product,"before":before["scene_id"],"after":after["scene_id"],"reason":f"{type(exc).__name__}: {str(exc)[:200]}"})
                if len(pairs)>=MAX_PAIRS: break
            if len(pairs)>=MAX_PAIRS: break
        if len(pairs)>=MAX_PAIRS: break
    report={"generated_at":datetime.now().astimezone().isoformat(),"stage":"darvaza_same_sensor_temporal_change",
            "pair_count":len(pairs),"pairs":pairs,"skipped":skipped,
            "limitations":["Only same-sensor, same-variable products are paired. Sentinel-1 pairs are additionally matched by relative orbit and orbit direction.",
              "Common valid pixels only; no-data is not interpreted as no change.",
              "Differences are exploratory screening signals, not proof of crater growth, damage or environmental cause.",
              "Season, incidence angle, atmosphere, surface moisture and residual registration differences can affect values."]}
    (OUT/"raster-pairs-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({"pair_count":len(pairs),"skipped":len(skipped),"products":sorted(set(x["product"] for x in pairs))},indent=2))
    return report

if __name__=="__main__": build()
