#!/usr/bin/env python3
"""Build co-registered, same-variable temporal change products for Darvaza S2/S1 archives."""
from __future__ import annotations
import json, os, re, calendar
from datetime import datetime, date, timezone
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import rasterio
from rasterio.warp import reproject, Resampling, transform_bounds
from rasterio.transform import array_bounds
from rasterio.shutil import copy as rio_copy
from pyproj import Transformer

ROOT=Path("build/module-backups/darvaza")
OUT=ROOT/"change"
MIN_GAP_DAYS=int(os.getenv("PAIR_MIN_GAP_DAYS","30"))
MIN_VALID_PCT=float(os.getenv("PAIR_MIN_VALID_PCT","20"))
MAX_PAIRS=int(os.getenv("PAIR_MAX_PAIRS","250"))
MAX_PAIRS_PER_SENSOR=int(os.getenv("PAIR_MAX_PAIRS_PER_SENSOR","100"))
S1_YEAR_PAIR_DOY_TOLERANCE=int(os.getenv("S1_YEAR_PAIR_DOY_TOLERANCE","20"))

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
    # Save a data-only transparent PNG. Titles and colour bars belong in the
    # UI, not inside a georeferenced image overlay.
    if not valid.any():
        raise ValueError("Cannot render a comparison preview with no valid pixels")
    limit=float(np.nanpercentile(np.abs(delta[valid]),98))
    if not np.isfinite(limit) or limit<=0:
        limit=1.0
    norm=matplotlib.colors.Normalize(vmin=-limit,vmax=limit,clip=True)
    rgba=matplotlib.colormaps["RdBu_r"](norm(np.nan_to_num(delta,nan=0.0)))
    rgba[...,3]=np.where(valid,0.92,0.0)
    plt.imsave(path,rgba)
    west,south,east,north=array_bounds(delta.shape[0],delta.shape[1],transform)
    bounds=transform_bounds(crs,"EPSG:4326",west,south,east,north,densify_pts=21)
    return [float(bounds[0]),float(bounds[1]),float(bounds[2]),float(bounds[3])]

def scalar_preview(values, valid, path, vmin, vmax, cmap):
    """Render a co-registered before/after source image on a shared colour scale."""
    if not valid.any():
        raise ValueError("Cannot render a source preview with no common valid pixels")
    if not np.isfinite(vmin) or not np.isfinite(vmax):
        raise ValueError("Source preview colour limits are not finite")
    if vmax <= vmin:
        vmax = vmin + 1.0
    norm = matplotlib.colors.Normalize(vmin=vmin, vmax=vmax, clip=True)
    rgba = matplotlib.colormaps[cmap](norm(np.nan_to_num(values, nan=vmin)))
    rgba[..., 3] = np.where(valid, 0.92, 0.0)
    path.parent.mkdir(parents=True, exist_ok=True)
    plt.imsave(path, rgba)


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
                if p.get("cog") and key in {"ndvi","ndmi","mndwi","lst","reflectance_red","reflectance_nir"}:
                    products[key]={"path":ROOT/"landsat"/p["cog"],"units":p.get("units","index" if key not in {"lst","reflectance_red","reflectance_nir"} else ("°C" if key=="lst" else "reflectance fraction")),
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
    """Match optical scenes by exact calendar/seasonal buckets as before."""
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


def matched_sentinel1_year_pairs(scenes):
    """Match S1 acquisitions across adjacent years on the same relative orbit.

    Exact month/day matching is too strict for a 6/12-day repeat orbit and
    often yields zero pairs when leap years shift the acquisition calendar.
    Preserve pass geometry and pair closest day-of-year acquisitions only.
    """
    from collections import defaultdict
    by_year=defaultdict(list)
    for row in scenes:
        dt=datetime.fromisoformat(row["acquired_at"].replace("Z","+00:00"))
        by_year[dt.year].append((dt,row))
    years=sorted(by_year)
    selected=[]
    tolerance=S1_YEAR_PAIR_DOY_TOLERANCE
    for previous_year,current_year in zip(years,years[1:]):
        if current_year-previous_year != 1:
            continue
        before_rows=sorted(by_year[previous_year],key=lambda x:x[0])
        after_rows=sorted(by_year[current_year],key=lambda x:x[0])
        candidates=[]
        for before_dt,before in before_rows:
            for after_dt,after in after_rows:
                doy_gap=abs(before_dt.timetuple().tm_yday-after_dt.timetuple().tm_yday)
                doy_gap=min(doy_gap,366-doy_gap)
                hour_gap=abs((before_dt.hour*60+before_dt.minute)-(after_dt.hour*60+after_dt.minute))
                if doy_gap<=tolerance and hour_gap<=60:
                    candidates.append((doy_gap,hour_gap,before_dt,after_dt,before,after))
        used_before=set()
        used_after=set()
        for _,__,before_dt,after_dt,before,after in sorted(candidates,key=lambda x:(x[0],x[1],x[3])):
            if before["scene_id"] in used_before or after["scene_id"] in used_after:
                continue
            if (after_dt-before_dt).days < 300:
                continue
            used_before.add(before["scene_id"])
            used_after.add(after["scene_id"])
            selected.append((before,after))
    return sorted(selected,key=lambda pair:(pair[0]["acquired_at"],pair[1]["acquired_at"]))

def build_moisture_pairs():
    source=ROOT/"surface-moisture/era5-land-soil-moisture-hourly.json"
    if not source.is_file(): return []
    payload=json.loads(source.read_text())
    hourly=payload.get("hourly") or {}
    stamps=hourly.get("time") or []
    variables=("soil_moisture_0_to_7cm","soil_moisture_7_to_28cm",
               "soil_moisture_28_to_100cm","soil_moisture_100_to_255cm")
    lat=float(payload.get("latitude"));lon=float(payload.get("longitude"))
    bounds=[lon-0.05,lat-0.05,lon+0.05,lat+0.05]
    parsed=[datetime.fromisoformat(x.replace("Z","+00:00")) for x in stamps]
    month_values={};day_values={};hour_values={}
    for variable in variables:
        vals=hourly.get(variable) or []
        if len(vals)!=len(parsed): continue
        months={};days={};hours={}
        for dt,value in zip(parsed,vals):
            if value is None: continue
            value=float(value)
            months.setdefault((dt.year,dt.month),[]).append(value)
            days.setdefault(dt.date().isoformat(),[]).append(value)
            hours[(dt.date().isoformat(),dt.hour)]=value
        month_values[variable]=months;day_values[variable]=days;hour_values[variable]=hours
    pairs=[]
    def add(variable,before_key,after_key,before_values,after_values,level,before_stamp,after_stamp):
        if len(pairs)>=120:return
        av=float(np.mean(before_values));bv=float(np.mean(after_values));delta=bv-av
        if not np.isfinite(delta):return
        stem=re.sub(r"[^A-Za-z0-9._-]+","_",f"era5land_{variable}_{level}_{before_stamp}_{after_stamp}")
        png=OUT/f"{stem}_delta.png"
        before_png=OUT/f"{stem}_before.png"; after_png=OUT/f"{stem}_after.png"
        vmin=min(av,bv); vmax=max(av,bv)
        if vmax<=vmin: vmax=vmin+1.0
        source_norm=matplotlib.colors.Normalize(vmin=vmin,vmax=vmax,clip=True)
        for value,path in ((av,before_png),(bv,after_png)):
            image_values=np.full((64,64),value,dtype=np.float32)
            source_rgba=matplotlib.colormaps["viridis"](source_norm(image_values))
            source_rgba[...,3]=0.92
            plt.imsave(path,source_rgba)
        fig,ax=plt.subplots(figsize=(5,4),dpi=130)
        im=ax.imshow([[delta]],cmap="RdBu_r",vmin=-0.15,vmax=0.15,
                     extent=(bounds[0],bounds[2],bounds[1],bounds[3]),origin="upper")
        ax.set_title(f"ERA5-Land {variable} · after − before")
        ax.set_xlabel("Approximate grid-cell longitude");ax.set_ylabel("Latitude")
        fig.colorbar(im,ax=ax,label="m³/m³");fig.tight_layout();fig.savefig(png,bbox_inches="tight");plt.close(fig)
        before_dt=datetime.fromisoformat(before_stamp.replace("Z","+00:00"))
        after_dt=datetime.fromisoformat(after_stamp.replace("Z","+00:00"))
        pairs.append({"id":stem,"product":"soil_moisture","label":variable.replace("_"," "),
          "source_id":"era5-land","before_scene_id":"ERA5-Land-"+before_stamp,
          "after_scene_id":"ERA5-Land-"+after_stamp,
          "before_date":before_dt.date().isoformat(),"after_date":after_dt.date().isoformat(),
          "before_acquired_at":before_stamp,"after_acquired_at":after_stamp,
          "resolution_m":9000,"common_valid_pixel_pct":100.0,
          "mean_delta":round(delta,6),"units":"m³/m³",
          "change_method":"same_era5_land_grid_cell_temporal_difference",
          "spatial_extent":"Approximate 0.1° ERA5-Land grid cell (~9 km); regional context, not crater-scale",
          "spatial_change_summary":{"units":"m³/m³","spatial_extent":"Approximate 0.1° ERA5-Land grid cell (~9 km); regional context, not crater-scale"},
          "preview_bounds_wgs84":bounds,"preview":png.name,
          "before_preview":before_png.name,"after_preview":after_png.name,
          "scientific_status":"regional_reanalysis_context_not_crater_scale"})
    for variable,months in month_values.items():
        keys=sorted(months)
        for month in range(1,13):
            years=sorted(y for y,m in keys if m==month)
            for y1,y2 in zip(years,years[1:]):
                k1=(y1,month);k2=(y2,month)
                e1=calendar.monthrange(y1,month)[1]*24;e2=calendar.monthrange(y2,month)[1]*24
                if len(months[k1])>=e1*.9 and len(months[k2])>=e2*.9:
                    a=datetime(y1,month,1,tzinfo=timezone.utc).isoformat().replace("+00:00","Z")
                    b=datetime(y2,month,1,tzinfo=timezone.utc).isoformat().replace("+00:00","Z")
                    add(variable,k1,k2,months[k1],months[k2],"year",a,b)
        for k1,k2 in zip(keys,keys[1:]):
            y1,m1=k1;y2,m2=k2
            if y1==y2 and (y2*12+m2)-(y1*12+m1)==1:
                e1=calendar.monthrange(y1,m1)[1]*24;e2=calendar.monthrange(y2,m2)[1]*24
                if len(months[k1])>=e1*.9 and len(months[k2])>=e2*.9:
                    a=datetime(y1,m1,1,tzinfo=timezone.utc).isoformat().replace("+00:00","Z")
                    b=datetime(y2,m2,1,tzinfo=timezone.utc).isoformat().replace("+00:00","Z")
                    add(variable,k1,k2,months[k1],months[k2],"month",a,b)
        days=day_values.get(variable,{})
        day_keys=sorted(k for k,v in days.items() if len(v)>=20)
        for d1,d2 in zip(day_keys[-61:],day_keys[-60:]):
            a_date=date.fromisoformat(d1);b_date=date.fromisoformat(d2)
            if a_date.year==b_date.year and a_date.month==b_date.month and (b_date-a_date).days==1:
                add(variable,d1,d2,days[d1],days[d2],"day",d1+"T00:00:00Z",d2+"T00:00:00Z")
        hours=hour_values.get(variable,{})
        for stamp in sorted({d for d,h in hours})[-3:]:
            for hour in range(23):
                if (stamp,hour) in hours and (stamp,hour+1) in hours:
                    add(variable,(stamp,hour),(stamp,hour+1),[hours[(stamp,hour)]],[hours[(stamp,hour+1)]],
                        "hour",f"{stamp}T{hour:02d}:00:00Z",f"{stamp}T{hour+1:02d}:00:00Z")
    return pairs

def build():
    OUT.mkdir(parents=True,exist_ok=True)
    rows=entries(); grouped={}
    for row in rows: grouped.setdefault((row["sensor"],row["group"]),[]).append(row)
    pairs=[]; skipped=[]
    # Process Sentinel-1 first so optical pair volume cannot starve the radar module.
    ordered_groups=sorted(grouped.items(),key=lambda item:(0 if item[0][0]=="sentinel-1-rtc" else 1,item[0][0],item[0][1]))
    for (sensor,group),scenes in ordered_groups:
        scenes.sort(key=lambda x:x["acquired_at"])
        sensor_pair_count=0
        matcher=matched_sentinel1_year_pairs if sensor=="sentinel-1-rtc" else matched_date_pairs
        for before,after in matcher(scenes):
            if sensor_pair_count>=MAX_PAIRS_PER_SENSOR:
                break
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
                    before_png=OUT/f"{stem}_before.png"; after_png=OUT/f"{stem}_after.png"
                    tags={"product":product,"sensor":sensor,"units":before["products"][product]["units"],
                          "before_scene_id":before["scene_id"],"after_scene_id":after["scene_id"],
                          "before_acquired_at":before["acquired_at"],"after_acquired_at":after["acquired_at"],
                          "common_valid_pixel_pct":round(float(valid.mean()*100),2),
                          "scientific_status":"exploratory_not_independently_validated",
                          "interpretation":"Same-variable, co-registered pixel difference; not independent ground truth."}
                    write_cog(d,valid,tr,crs,cog,tags)
                    joint=np.concatenate([b[valid],a[valid]])
                    vmin=float(np.nanpercentile(joint,2)); vmax=float(np.nanpercentile(joint,98))
                    cmap="magma" if product=="lst" else "viridis"
                    scalar_preview(b,valid,before_png,vmin,vmax,cmap)
                    scalar_preview(a,valid,after_png,vmin,vmax,cmap)
                    preview_bounds=preview(d,valid,png,f"{before['products'][product]['label']} · after − before",before["products"][product]["units"],tr,crs)
                    pairs.append({"id":stem,"product":product,"label":before["products"][product]["label"],
                      "source_id":sensor,"before_scene_id":before["scene_id"],"after_scene_id":after["scene_id"],
                      "before_date":bd.date().isoformat(),"after_date":ad.date().isoformat(),
                      "before_acquired_at":before["acquired_at"],"after_acquired_at":after["acquired_at"],
                      "temporal_gap_days":round(gap,3),"crs":crs.to_string(),"resolution_m":float(max(res)),"units":before["products"][product]["units"],
                      "common_valid_pixel_pct":round(float(valid.mean()*100),2),
                      "preview_bounds_wgs84":preview_bounds,
                      "mean_delta":round(float(np.nanmean(d[valid])),6),
                      "median_delta":round(float(np.nanmedian(d[valid])),6),
                      "positive_change_pct":round(float((d[valid]>0).mean()*100),2),
                      "negative_change_pct":round(float((d[valid]<0).mean()*100),2),
                      "files":{"delta":cog.name},"preview":png.name,
                      "before_preview":before_png.name,"after_preview":after_png.name,
                      "assets":{},"scientific_status":"exploratory_not_independently_validated"})
                    sensor_pair_count+=1
                except Exception as exc:
                    skipped.append({"sensor":sensor,"product":product,"before":before["scene_id"],"after":after["scene_id"],"reason":f"{type(exc).__name__}: {str(exc)[:200]}"})
                if len(pairs)>=MAX_PAIRS: break
            if len(pairs)>=MAX_PAIRS: break
        if len(pairs)>=MAX_PAIRS: break
    pairs.extend(build_moisture_pairs())
    landcover_report=OUT/"landcover-history-report.json"
    if landcover_report.is_file():
        pairs.extend(json.loads(landcover_report.read_text()).get("pairs",[]))
    report={"generated_at":datetime.now().astimezone().isoformat(),"stage":"darvaza_same_sensor_temporal_change",
            "pair_count":len(pairs),"pairs":pairs,"skipped":skipped,
            "limitations":["Only same-sensor, same-variable products are paired. Sentinel-1 pairs are additionally matched by relative orbit and orbit direction.",
              "Common valid pixels only; no-data is not interpreted as no change.",
              "Differences are exploratory screening signals, not proof of crater growth, damage or environmental cause.",
              "ERA5-Land moisture comparisons use one approximate ~9 km grid cell and are regional context, not crater-scale spatial measurements.",
              "Season, incidence angle, atmosphere, surface moisture and residual registration differences can affect values."]}
    (OUT/"raster-pairs-report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({"pair_count":len(pairs),"skipped":len(skipped),"products":sorted(set(x["product"] for x in pairs))},indent=2))
    return report

if __name__=="__main__": build()
