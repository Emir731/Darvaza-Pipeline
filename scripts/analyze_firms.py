"""Analyse NASA FIRMS CSV detections without turning hotspots into crater temperatures."""
from __future__ import annotations
import csv,json,math
from collections import Counter,defaultdict
from pathlib import Path
import sys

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

def analyse(manifest, build_root):
    aoi=manifest["aoi"]; center=aoi["center"]; bbox=aoi["bbox"]
    west,south,east,north=bbox
    rows=[]; files_seen=0
    for obs in manifest["observations"]:
        if obs["source_id"] not in {"viirs-375m","modis-thermal"}: continue
        for asset in obs["assets"]:
            if asset.get("media_type")!="text/csv": continue
            path=build_root/asset["href"]
            if not path.is_file(): continue
            files_seen+=1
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
    manifest.setdefault("time_series",{})["thermal_activity"]=result
    return result

def main():
    root=Path(sys.argv[1] if len(sys.argv)>1 else "build")
    path=root/"manifest.json"
    manifest=json.loads(path.read_text(encoding="utf-8"))
    report=analyse(manifest,root)
    path.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\\n",encoding="utf-8")
    (root/"firms-analysis.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\\n",encoding="utf-8")
    print(f"FIRMS analysis: {report['total_detections']} detections from {report['input_csv_files']} CSV files")
if __name__=="__main__": main()
