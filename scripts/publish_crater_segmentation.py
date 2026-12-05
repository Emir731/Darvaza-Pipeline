"""Publish exploratory crater segmentation candidates without claiming validation."""
from __future__ import annotations
import argparse,json,shutil
from pathlib import Path
from datetime import datetime,timezone
p=argparse.ArgumentParser()
p.add_argument("--manifest",type=Path,required=True)
p.add_argument("--report",type=Path,required=True)
p.add_argument("--validation",type=Path,default=None)
p.add_argument("--source-dir",type=Path,required=True)
p.add_argument("--asset-dir",type=Path,required=True)
a=p.parse_args()
manifest=json.loads(a.manifest.read_text())
report=json.loads(a.report.read_text())
validation=(json.loads(a.validation.read_text()) if a.validation and a.validation.is_file() else {
  "status":"pending_independent_evidence",
  "reference_validation_performed":False,
  "reason":"No independent reference-validation report was generated; automated segmentation QA is not independent scientific validation."
})
published=[]
for row in report["results"]:
    source=a.source_dir/row["scene_id"]
    dest=a.asset_dir/row["scene_id"]
    dest.mkdir(parents=True,exist_ok=True)
    names=[Path(row["assets"]["geojson"]).name,Path(row["assets"]["consensus"]).name,Path(row["assets"]["preview"]).name]
    names += [x["mask"] for x in row["candidates"]]
    assets=[]
    for name in sorted(set(names)):
        src=source/name
        if not src.is_file(): raise SystemExit(f"Missing segmentation asset: {src}")
        target=dest/name
        shutil.copy2(src,target)
        media="application/geo+json" if name.endswith(".geojson") else "image/png" if name.endswith(".png") else "image/tiff; application=geotiff"
        assets.append({"href":target.relative_to(a.manifest.parent).as_posix(),"media_type":media,"title":name})
    published.append({"scene_id":row["scene_id"],"acquired_at":row["acquired_at"],
      "processing_version":report.get("processing_version","sentinel2-candidate/0.2"),
      "candidate_count":row["candidate_count"],"valid_pixel_pct":row["valid_pixel_pct"],
      "candidate_quality_status":row.get("candidate_quality_status"),
      "candidate_area_sensitivity_m2":row["candidate_area_sensitivity_m2"],
      "candidate_area_diagnostics":row.get("candidate_area_diagnostics"),
      "area_uncertainty_status":row["area_uncertainty_status"],"reference_validation_status":row["reference_validation_status"],
      "assets":assets})
series = manifest.setdefault("time_series",{}).get("crater_segmentation") or {}
by_scene = {str(row.get("scene_id")): row for row in series.get("candidate_scenes",[]) if row.get("scene_id")}
for row in published:
    by_scene[row["scene_id"]] = row
candidate_scenes = sorted(by_scene.values(), key=lambda row: str(row.get("acquired_at") or ""))
rejections_by_scene = {str(row.get("scene_id")): row for row in series.get("quality_rejections", []) if row.get("scene_id")}
for row in report.get("quality_rejections", []):
    rejections_by_scene[str(row["scene_id"])] = row
for row in published:
    rejections_by_scene.pop(str(row["scene_id"]), None)
quality_rejections = sorted(rejections_by_scene.values(), key=lambda row: str(row.get("acquired_at") or ""))
manifest.setdefault("time_series",{})["crater_segmentation"]={
  "generated_at":report["generated_at"],"status":"exploratory_candidates_not_verified",
  "source":"Sentinel-2 L2A","method":report["method"],
  "processing_version":report.get("processing_version","sentinel2-candidate/0.2"),
  "scenes_processed":len(candidate_scenes),"candidate_scenes":candidate_scenes,
  "quality_rejected_count":len(quality_rejections),"quality_rejections":quality_rejections,
  "validated_boundary_available":False,"validated_area_m2":None,
  "algorithmic_sensitivity_is_confidence_interval":False,
  "area_interpretation":"Candidate mask area sensitivity only; not a validated crater area.",
  "independent_validation":validation,
  "limitations":report["limitations"]}
manifest["generated_at"]=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
a.manifest.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
print(f"Published {len(published)} candidate scenes; validated boundary remains unavailable")
