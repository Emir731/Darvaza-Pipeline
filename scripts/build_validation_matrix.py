"""Build an explicit independent-validation matrix for every published scientific product.

This report separates pipeline/raster QA from independent scientific validation. It does not
promote catalogue counts, repeated CI runs or internal consistency checks to independent proof.
"""
from __future__ import annotations
import json,sys
from datetime import datetime,timezone
from pathlib import Path

PRODUCTS=[
 {"id":"crater_boundary","title":"Crater perimeter segmentation","sources":["sentinel-2-l2a"],
  "evidence":["High-resolution orthorectified reference imagery at <=5 m (prefer <=1 m)","Two independent expert delineations and reviewer sign-off","IoU, Dice, boundary F1 and Hausdorff-distance report"],
  "notes":"Sentinel-2 candidate polygons are exploratory. The 20 m B11/SCL bands are resampled to a 10 m grid."},
 {"id":"crater_area","title":"Crater area and boundary uncertainty","sources":["sentinel-2-l2a"],
  "evidence":["Independent reference perimeter","Reference area in a projected metric CRS","Boundary perturbation / positional-error model and area confidence interval"],
  "notes":"Candidate algorithm min/median/max is sensitivity analysis, not a confidence interval."},
 {"id":"sentinel1_rtc","title":"Sentinel-1 RTC backscatter","sources":["sentinel-1-rtc"],
  "evidence":["Independent RTC processing of the same S1 GRD acquisitions or a second authoritative RTC provider","Geolocation control points and VV/VH radiometric comparison","Incidence-angle / terrain / border-noise QA with documented tolerances"],
  "notes":"Microsoft Planetary Computer supplies upstream RTC; local processing clips and converts linear power to dB."},
 {"id":"landsat_optical_lst","title":"Landsat optical indices and ST_B10","sources":["landsat-c2-l2"],
  "evidence":["Independent surface-temperature reference or suitable independent thermal product","Stable-target reflectance checks and cloud/shadow QA audit","Cross-date co-registration and independent change reference"],
  "notes":"ST_B10 is land-surface temperature, not flame or crater-core temperature."},
 {"id":"temporal_change","title":"Before/after and spectral change products","sources":["landsat-c2-l2"],
  "evidence":["Independent high-resolution reference for each date pair","Co-registration residuals on stable control features","Confusion / error assessment of change classes"],
  "notes":"Index differences are screening signals, not proof of physical crater growth."},
 {"id":"firms_hotspots","title":"FIRMS VIIRS/MODIS hotspot detections","sources":["viirs-375m","modis-thermal"],
  "evidence":["Provider/product/time-window provenance and confidence filtering","Comparison against an independent active-fire dataset or ground observation log","Overpass, cloud, pixel-size and detection-limit assessment"],
  "notes":"Zero detections means none were returned in the queried windows; it does not prove inactivity or a zero temperature."}
]

def build(manifest):
    observations=manifest.get("observations",[])
    matrix=[]
    for p in PRODUCTS:
        obs=[o for o in observations if o.get("source_id") in p["sources"]]
        processed=[o for o in obs if o.get("processed_at")]
        assets=[a for o in processed for a in o.get("assets",[]) if a.get("role") in {"cog","mask","change"}]
        if p["id"]=="crater_boundary":
            seg=manifest.get("time_series",{}).get("crater_segmentation",{})
            pipeline_evidence={"candidate_scenes":len(seg.get("candidate_scenes",[])),
              "validated_boundary_available":bool(seg.get("validated_boundary_available",False))}
        elif p["id"]=="crater_area":
            seg=manifest.get("time_series",{}).get("crater_segmentation",{})
            pipeline_evidence={"candidate_scenes":len(seg.get("candidate_scenes",[])),
              "validated_area_m2":seg.get("validated_area_m2")}
        elif p["id"]=="temporal_change":
            pipeline_evidence={"published_change_products":len(manifest.get("change_products",[]))}
        elif p["id"]=="firms_hotspots":
            thermal=manifest.get("time_series",{}).get("thermal_activity",{})
            pipeline_evidence={"reported_detections":thermal.get("total_detections",0),
              "queried_csv_files":thermal.get("input_csv_files",0)}
        else:
            pipeline_evidence={"catalogue_observations":len(obs),"processed_observations":len(processed),
              "raster_assets":len(assets)}
        independent_status="pending_independent_evidence"
        independent_complete=False
        if p["id"] in {"crater_boundary","crater_area"}:
            validation=manifest.get("time_series",{}).get("crater_segmentation",{}).get("independent_validation",{})
            if validation.get("reference_validation_performed") is True:
                passed=bool(validation.get("summary",{}).get("criteria_met"))
                independent_status="reference_metrics_passed" if passed else "reference_metrics_below_operational_thresholds"
                independent_complete=passed
        matrix.append({**p,"pipeline_evidence":pipeline_evidence,
          "automated_qa_status":"pipeline_products_available" if processed or any(bool(v) for v in pipeline_evidence.values()) else "discovery_only",
          "independent_validation_status":independent_status,
          "independent_validation_complete":independent_complete})
    return {"generated_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
      "overall_status":"independent_validation_pending",
      "automated_qa_is_independent_validation":False,
      "products":matrix,
      "interpretation":"Automated tests, raster metadata checks, repeated CI runs and internal cross-sensor consistency do not independently validate the scientific interpretation.",
      "release_rule":"Do not label any product independently validated until its product-specific evidence is attached, reviewed and its validation report passes."}

def main():
    path=Path(sys.argv[1] if len(sys.argv)>1 else "build/manifest.json")
    data=json.loads(path.read_text(encoding="utf-8"))
    report=build(data)
    data.setdefault("time_series",{})["scientific_validation"]=report
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    out=path.with_name("scientific-validation-matrix.json")
    out.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    print(f"Validation matrix: {len(report['products'])} products; independent validation remains pending")
if __name__=="__main__": main()
