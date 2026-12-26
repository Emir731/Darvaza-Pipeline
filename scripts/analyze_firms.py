# Full-archive backfill trigger path: the discovery workflow watches this script for [full-archive] commits.
# Full-archive trigger: historical FIRMS detections are backfilled when the commit message includes [full-archive].
"""Analyse NASA FIRMS CSV detections without turning hotspots into crater temperatures."""
from __future__ import annotations
import csv,json,math,calendar
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

def haversine_km(lat1,lon1,lat2,lon2):
    r=6371.0088
    p1,p2=math.radians(lat1),math.radians(lat2)
    dp=math.radians(lat2-lat1); dl=math.radians(lon2-lon1)
    a=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.asin(min(1,math.sqrt(a)))

def confidence_class(value):
    raw=str(value or "").strip().lower()
    if raw in {"h","high"}: return "high"
    if raw in {"n","nominal","medium"}: return "nominal"
    if raw in {"l","low"}: return "low"
    try:
        n=float(raw)
        return "high" if n>=80 else "nominal" if n>=50 else "low"
    except ValueError:
        return "unknown"

def _covered_month(covered,year,month):
    days=calendar.monthrange(year,month)[1]
    return all(date(year,month,day).isoformat() in covered for day in range(1,days+1))

def _fire_grid(rows,source,center,resolution_m):
    size=max(1,int(math.ceil(3000.0/resolution_m)))
    grid=np.zeros((size,size),dtype=np.float32)
    lat0=float(center["lat"]); lon0=float(center["lon"])
    xscale=111320.0*math.cos(math.radians(lat0)); yscale=111320.0
    for row in rows:
        if row["source_id"]!=source: continue
        x=(row["longitude"]-lon0)*xscale
        y=(row["latitude"]-lat0)*yscale
        col=int(math.floor((x+1500.0)/resolution_m))
        rr=int(math.floor((1500.0-y)/resolution_m))
        if 0<=rr<size and 0<=col<size: grid[rr,col]+=1
    return grid

def _make_fire_pairs(rows,covered_dates,manifest,build_root):
    center=manifest["aoi"]["center"]
    out_dir=Path(build_root)/"assets"/"firms-change"
    out_dir.mkdir(parents=True,exist_ok=True)
    pairs=[]
    for source,resolution in (("viirs-375m",375),("modis-thermal",1000)):
        covered=sorted(covered_dates.get(source,set()))
        covered_set=set(covered)
        by_month=defaultdict(list); by_day=defaultdict(list); by_hour=defaultdict(list)
        for row in rows:
            if row["source_id"]!=source: continue
            stamp=row["date"]
            if stamp not in covered_set: continue
            dt=datetime.fromisoformat(stamp+"T"+str(int(row.get("time") or 0)//100).zfill(2)+":00:00+00:00")
            by_month[(dt.year,dt.month)].append(row)
            by_day[stamp].append(row)
            by_hour[(stamp,dt.hour)].append(row)
        windows=[]
        # Same calendar month in different years: annual comparison.
        month_keys=sorted({(date.fromisoformat(stamp).year,date.fromisoformat(stamp).month) for stamp in covered})
        for month in range(1,13):
            years=sorted(year for year,month_value in month_keys if month_value==month)
            for y1,y2 in zip(years,years[1:]):
                if _covered_month(covered_set,y1,month) and _covered_month(covered_set,y2,month):
                    windows.append((date(y1,month,1),date(y1,month,calendar.monthrange(y1,month)[1]),
                                    date(y2,month,1),date(y2,month,calendar.monthrange(y2,month)[1]),"month_same_month_across_years"))
        # Same year, adjacent calendar months.
        for (y1,m1),(y2,m2) in zip(month_keys,month_keys[1:]):
            if y1==y2 and (y2*12+m2)-(y1*12+m1)==1 and _covered_month(covered_set,y1,m1) and _covered_month(covered_set,y2,m2):
                windows.append((date(y1,m1,1),date(y1,m1,calendar.monthrange(y1,m1)[1]),
                                date(y2,m2,1),date(y2,m2,calendar.monthrange(y2,m2)[1]),"month_to_month"))
        # Same month, adjacent fully observed days.
        for (d1,d2) in zip(covered[-61:],covered[-60:]):
            a=date.fromisoformat(d1); b=date.fromisoformat(d2)
            if a.year==b.year and a.month==b.month and (b-a).days==1:
                windows.append((a,a,b,b,"day_to_day"))
        # Same date, adjacent hours; only retain windows with at least one detection.
        hour_windows=0
        for stamp in sorted(by_day)[-5:]:
            hours=sorted(h for (d,h) in by_hour if d==stamp)
            if not hours: continue
            for h1,h2 in zip(range(23),range(1,24)):
                before=by_hour.get((stamp,h1),[]); after=by_hour.get((stamp,h2),[])
                if not before and not after: continue
                windows.append((date.fromisoformat(stamp),date.fromisoformat(stamp),
                                date.fromisoformat(stamp),date.fromisoformat(stamp),
                                f"hour_to_hour:{h1:02d}:{h2:02d}"))
                hour_windows+=1
                if hour_windows>=60: break
            if hour_windows>=60: break
        for start_a,end_a,start_b,end_b,kind in windows:
            if len(pairs)>=240: break
            if kind.startswith("hour_to_hour"):
                h1,h2=map(int,kind.split(":")[1:])
                a_rows=by_hour.get((start_a.isoformat(),h1),[])
                b_rows=by_hour.get((start_b.isoformat(),h2),[])
                before_stamp=start_a.isoformat()+f"T{h1:02d}:00:00Z"
                after_stamp=start_b.isoformat()+f"T{h2:02d}:00:00Z"
            else:
                a_rows=[r for r in rows if r["source_id"]==source and start_a.isoformat()<=r["date"]<=end_a.isoformat()]
                b_rows=[r for r in rows if r["source_id"]==source and start_b.isoformat()<=r["date"]<=end_b.isoformat()]
                before_stamp=start_a.isoformat()+"T00:00:00Z"
                after_stamp=start_b.isoformat()+"T00:00:00Z"
            ga=_fire_grid(a_rows,source,center,resolution); gb=_fire_grid(b_rows,source,center,resolution)
            delta=gb-ga
            if not np.any(ga) and not np.any(gb): continue
            stem=f"{source}_{kind}_{before_stamp[:16]}_{after_stamp[:16]}".replace(":","").replace("-","").replace("T","_")
            stem="".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in stem)
            png=out_dir/(stem+"_delta.png")
            before_png=out_dir/(stem+"_before.png")
            after_png=out_dir/(stem+"_after.png")
            joint=np.concatenate([ga.ravel(),gb.ravel()])
            source_limit=max(1.0,float(np.nanpercentile(joint,98)))
            source_norm=plt.Normalize(vmin=0.0,vmax=source_limit,clip=True)
            source_cmap=plt.get_cmap("inferno")
            for grid,path in ((ga,before_png),(gb,after_png)):
                source_rgba=source_cmap(source_norm(grid.astype(np.float32)))
                source_rgba[...,3]=np.where(grid>0,0.88,0.0)
                plt.imsave(path,source_rgba)
            delta_limit=max(1.0,float(np.nanpercentile(np.abs(delta),98)))
            delta_norm=plt.Normalize(vmin=-delta_limit,vmax=delta_limit,clip=True)
            rgba=plt.get_cmap("RdBu_r")(delta_norm(delta.astype(np.float32)))
            rgba[...,3]=0.82
            plt.imsave(png,rgba)
            before_date=start_a.isoformat();after_date=start_b.isoformat()
            pair={"id":stem,"product":"fire","label":f"{source} hotspot-count difference",
              "source_id":source,"before_scene_id":f"FIRMS-{source}-{before_date}",
              "after_scene_id":f"FIRMS-{source}-{after_date}",
              "before_date":before_date,"after_date":after_date,
              "before_acquired_at":before_stamp,"after_acquired_at":after_stamp,
              "resolution_m":resolution,"common_valid_pixel_pct":100.0,
              "mean_delta":round(float(delta.mean()),4),"units":"detections per source-sized cell",
              "change_method":"point_count_grid","preview":str(png.relative_to(build_root)),
              "before_preview":str(before_png.relative_to(build_root)),
              "after_preview":str(after_png.relative_to(build_root)),
              "assets":{"before_preview":str(before_png.relative_to(build_root)),
                        "after_preview":str(after_png.relative_to(build_root)),
                        "delta_preview":str(png.relative_to(build_root))},
              "before_detection_count":int(ga.sum()),"after_detection_count":int(gb.sum()),
              "net_detection_change":int(gb.sum()-ga.sum()),
              "scientific_status":"exploratory_not_independently_validated",
              "spatial_extent":"3 km x 3 km around Darvaza reference point",
              "comparison_window":kind}
            pairs.append(pair)
    return pairs

def analyse(manifest, build_root):
    aoi=manifest["aoi"]; center=aoi["center"]; bbox=aoi["bbox"]
    west,south,east,north=bbox
    rows=[]; files_seen=0; covered_dates=defaultdict(set)
    for obs in manifest["observations"]:
        if obs["source_id"] not in {"viirs-375m","modis-thermal"}: continue
        for asset in obs["assets"]:
            if asset.get("media_type")!="text/csv": continue
            path=build_root/asset["href"]
            if not path.is_file(): continue
            files_seen+=1
            obs_date=str(obs.get("acquired_at") or "")[:10]
            if obs_date: covered_dates[obs["source_id"]].add(obs_date)
            with path.open(newline="",encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    try:
                        lat=float(row["latitude"]); lon=float(row["longitude"])
                    except (KeyError,TypeError,ValueError):
                        continue
                    if not (south<=lat<=north and west<=lon<=east): continue
                    try: frp=float(row.get("frp") or row.get("FRP") or "nan")
                    except ValueError: frp=float("nan")
                    rows.append({"source_id":obs["source_id"],"sensor":row.get("instrument") or row.get("satellite") or obs["scene_id"].split("-")[0],
                      "date":row.get("acq_date") or obs["acquired_at"][:10],"time":row.get("acq_time"),
                      "latitude":lat,"longitude":lon,"distance_km":haversine_km(center["lat"],center["lon"],lat,lon),
                      "confidence":confidence_class(row.get("confidence")),"frp_mw":frp,
                      "daynight":row.get("daynight")})
    confidence=Counter(x["confidence"] for x in rows)
    by_source=defaultdict(list)
    for row in rows: by_source[row["source_id"]].append(row)
    source_stats={}
    for source in ("viirs-375m","modis-thermal"):
        subset=by_source[source]
        valid_frp=[x["frp_mw"] for x in subset if math.isfinite(x["frp_mw"])]
        source_stats[source]={
          "detections":len(subset),"high_confidence":sum(x["confidence"]=="high" for x in subset),
          "nominal_or_high":sum(x["confidence"] in {"high","nominal"} for x in subset),
          "low_confidence":sum(x["confidence"]=="low" for x in subset),
          "within_0_5km":sum(x["distance_km"]<=.5 for x in subset),
          "within_1km":sum(x["distance_km"]<=1 for x in subset),
          "within_3km":sum(x["distance_km"]<=3 for x in subset),
          "frp_mw_median":round(sorted(valid_frp)[len(valid_frp)//2],3) if valid_frp else None,
          "first_date":min((x["date"] for x in subset),default=None),
          "last_date":max((x["date"] for x in subset),default=None)}
    result={
      "method":"FIRMS point-detection quality summary; AOI-bounded coordinates; confidence classes; haversine distance to crater centre",
      "input_csv_files":files_seen,"total_detections":len(rows),"confidence_counts":dict(confidence),
      "by_source":source_stats,
      "status":"no_detections_in_queried_period" if not rows else "detections_available_exploratory",
      "scientific_status":"exploratory_not_independently_validated",
      "temperature_estimate_c":None,
      "limitations":["A FIRMS detection is a satellite hotspot pixel, not a measured crater temperature or flame perimeter.",
        "No detection does not demonstrate that the crater was inactive; overpass timing, cloud, pixel size and detection thresholds limit observation.",
        "NRT and standard-processing products can differ; platform, product family and query dates must be retained.",
        "Spatial distance from the crater centre is descriptive and is not a crater-footprint boundary."]}
    fire_pairs=_make_fire_pairs(rows,covered_dates,manifest,build_root)
    result["daily_detection_counts"]={}
    daily=defaultdict(int)
    for row in rows: daily[(row["source_id"],row["date"])]+=1
    for source,dates in covered_dates.items():
        result["daily_detection_counts"][source]=[
            {"date":stamp,"detections":daily.get((source,stamp),0)}
            for stamp in sorted(dates)
        ]
    result["covered_daily_files"]={source:len(days) for source,days in covered_dates.items()}
    result["comparison_pair_count"]=len(fire_pairs)
    manifest.setdefault("change_products",[])
    manifest.setdefault("before_after_pairs",[])
    for pair in fire_pairs:
        manifest["change_products"]=[x for x in manifest["change_products"] if x.get("id")!=pair["id"]]+[pair]
        manifest["before_after_pairs"]=[x for x in manifest["before_after_pairs"] if x.get("id")!=pair["id"]]+[pair]
    manifest.setdefault("time_series",{})["thermal_activity"]=result
    return result

def main():
    root=Path(sys.argv[1] if len(sys.argv)>1 else "build")
    path=root/"manifest.json"
    manifest=json.loads(path.read_text(encoding="utf-8"))
    report=analyse(manifest,root)
    path.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    (root/"firms-analysis.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(f"FIRMS analysis: {report['total_detections']} detections from {report['input_csv_files']} CSV files")
if __name__=="__main__": main()
