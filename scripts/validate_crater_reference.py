"""Compare candidate masks to an independently sourced expert reference polygon.

The script deliberately emits a pending report when the reference is absent. It never
turns algorithmic repeatability or synthetic test polygons into independent validation.
"""
from __future__ import annotations
import json,sys
from pathlib import Path
import numpy as np
import rasterio
from rasterio.features import rasterize
from shapely.geometry import shape
from shapely.ops import unary_union, transform as transform_geometry
from pyproj import Transformer
from scipy import ndimage

ROOT=Path(__file__).resolve().parents[1]
DEFAULT_REF=ROOT/"reference/crater-boundary.geojson"
DEFAULT_META=ROOT/"reference/reference-metadata.json"
TOLERANCE_M=20.0

def validate_reference_metadata(meta):
    required=("reference_id","source_url","image_acquisition_date","annotation_date","resolution_m","coordinate_reference_system",
      "annotator_id","independent_reviewer_id","annotation_protocol","license",
      "independent_of_model","reference_not_derived_from_candidate","reviewer_approved","review_date",
      "horizontal_accuracy_m","annotation_uncertainty_m","co_registration_rmse_m","uncertainty_model")
    missing=[k for k in required if k not in meta or meta[k] in (None,"")]
    if missing: raise ValueError("Reference metadata missing: "+", ".join(missing))
    if meta["independent_of_model"] is not True or meta["reference_not_derived_from_candidate"] is not True:
        raise ValueError("Reference must be independently created and not derived from model candidates")
    if meta["annotator_id"]==meta["independent_reviewer_id"]:
        raise ValueError("Independent reviewer must differ from annotator")
    if meta["reviewer_approved"] is not True:
        raise ValueError("Independent reviewer sign-off is required")
    if float(meta["resolution_m"])>5:
        raise ValueError("Reference image resolution must be 5 m or finer for this validation protocol")
    if not str(meta["source_url"]).startswith(("https://","http://")):
        raise ValueError("Reference source URL must be traceable")
    if meta["uncertainty_model"]!="independent_1sigma_gaussian":
        raise ValueError("Uncertainty inputs must declare independent 1-sigma Gaussian errors")
    for key in ("horizontal_accuracy_m","annotation_uncertainty_m","co_registration_rmse_m"):
        if float(meta[key])<0: raise ValueError(f"{key} must be non-negative")
    return True

def overlap_metrics(pred,ref):
    pred=np.asarray(pred,dtype=bool); ref=np.asarray(ref,dtype=bool)
    tp=int(np.logical_and(pred,ref).sum())
    fp=int(np.logical_and(pred,~ref).sum())
    fn=int(np.logical_and(~pred,ref).sum())
    union=tp+fp+fn
    iou=tp/union if union else 1.0
    dice=2*tp/(2*tp+fp+fn) if (2*tp+fp+fn) else 1.0
    precision=tp/(tp+fp) if tp+fp else 0.0
    recall=tp/(tp+fn) if tp+fn else 0.0
    return {"intersection_over_union":iou,"dice":dice,"precision":precision,"recall":recall,
      "true_positive_pixels":tp,"false_positive_pixels":fp,"false_negative_pixels":fn}

def boundary_f1(pred,ref,tolerance_px):
    pb=pred & ~ndimage.binary_erosion(pred)
    rb=ref & ~ndimage.binary_erosion(ref)
    if not pb.any() or not rb.any(): return {"boundary_f1":0.0,"boundary_precision":0.0,"boundary_recall":0.0}
    dref=ndimage.distance_transform_edt(~rb)
    dpred=ndimage.distance_transform_edt(~pb)
    p=float((dref[pb]<=tolerance_px).mean())
    r=float((dpred[rb]<=tolerance_px).mean())
    return {"boundary_f1":2*p*r/(p+r) if p+r else 0.0,"boundary_precision":p,"boundary_recall":r}

def boundary_distance_metrics(pred,ref,pixel_size_m):
    pb=pred & ~ndimage.binary_erosion(pred)
    rb=ref & ~ndimage.binary_erosion(ref)
    if not pb.any() or not rb.any():
        return {"symmetric_hausdorff_m":None,"mean_symmetric_boundary_distance_m":None,"p95_boundary_distance_m":None}
    dref=ndimage.distance_transform_edt(~rb)[pb]*pixel_size_m
    dpred=ndimage.distance_transform_edt(~pb)[rb]*pixel_size_m
    distances=np.concatenate([dref,dpred])
    return {"symmetric_hausdorff_m":float(max(dref.max(),dpred.max())),
      "mean_symmetric_boundary_distance_m":float(distances.mean()),
      "p95_boundary_distance_m":float(np.percentile(distances,95))}

def run(report_path,reference_path=DEFAULT_REF,metadata_path=DEFAULT_META):
    report=json.loads(Path(report_path).read_text())
    output={"scientific_status":"pending_independent_reference","reference_validation_performed":False,
      "reason":"No independently annotated high-resolution reference polygon and metadata have been supplied.",
      "required_reference":{"geojson":str(reference_path.relative_to(ROOT)),"metadata":str(metadata_path.relative_to(ROOT)),
        "minimum_resolution_m":5,"two_distinct_expert_roles":True}}
    if not Path(reference_path).is_file() or not Path(metadata_path).is_file():
        out=Path(report_path).with_name("independent-validation-report.json")
        out.write_text(json.dumps(output,indent=2)+"\n")
        print("PENDING: independent reference polygon/metadata missing; no validation metrics claimed")
        return output
    meta=json.loads(Path(metadata_path).read_text())
    validate_reference_metadata(meta)
    ref=json.loads(Path(reference_path).read_text())
    features=ref.get("features",[])
    if not features: raise ValueError("Reference GeoJSON has no features")
    reference_geom=unary_union([shape(x["geometry"]) for x in features])
    if reference_geom.is_empty or not reference_geom.is_valid: raise ValueError("Invalid reference geometry")
    results=[]
    base=Path(report_path).parent
    sigma=float(np.sqrt(sum(float(meta[k])**2 for k in
      ("horizontal_accuracy_m","annotation_uncertainty_m","co_registration_rmse_m"))))
    radius95=1.96*sigma
    for scene in report["results"]:
        consensus_path=base/scene["assets"]["consensus"]
        with rasterio.open(consensus_path) as ds:
            consensus=ds.read(1)
            pred=consensus>=0.5
            transformer=Transformer.from_crs(meta["coordinate_reference_system"],ds.crs,always_xy=True)
            projected_reference=transform_geometry(transformer.transform,reference_geom)
            ref_mask=rasterize([(projected_reference,1)],out_shape=pred.shape,transform=ds.transform,fill=0,dtype="uint8")>0
            metrics=overlap_metrics(pred,ref_mask)
            pixel_size=float(abs(ds.transform.a))
            metrics.update(boundary_f1(pred,ref_mask,TOLERANCE_M/pixel_size))
            metrics.update(boundary_distance_metrics(pred,ref_mask,pixel_size))
            reference_area=float(projected_reference.area)
            candidate_area=float(pred.sum()*abs(ds.transform.a*ds.transform.e))
            area_inner=projected_reference.buffer(-radius95)
            area_outer=projected_reference.buffer(radius95)
            area_lower=float(area_inner.area) if not area_inner.is_empty else 0.0
            area_upper=float(area_outer.area)
            metrics.update({"reference_area_m2":reference_area,"consensus_candidate_area_m2":candidate_area,
              "area_bias_m2":candidate_area-reference_area,
              "relative_area_error_pct":abs(candidate_area-reference_area)/reference_area*100 if reference_area else None,
              "reference_area_positional_95pct_envelope_m2":{"lower":area_lower,"upper":area_upper},
              "combined_positional_sigma_m":sigma,"buffer_radius_95pct_m":radius95})
            results.append({"scene_id":scene["scene_id"],"evaluated_mask":"candidate-consensus.tif",
              "candidate_variant_count":scene["candidate_count"],**metrics})
    if not results: raise ValueError("No candidate consensus masks available for independent comparison")
    iou=float(np.median([x["intersection_over_union"] for x in results]))
    dice=float(np.median([x["dice"] for x in results]))
    bf1=float(np.median([x["boundary_f1"] for x in results]))
    area_err=float(np.median([x["relative_area_error_pct"] for x in results]))
    output={"scientific_status":"independent_reference_comparison_completed",
      "reference_validation_performed":True,"reference_metadata":meta,
      "protocol":{"evaluated_model":"precomputed majority-vote candidate consensus; no candidate is selected using reference scores",
        "boundary_tolerance_m":TOLERANCE_M,"metrics":["IoU","Dice","precision","recall","boundary F1","symmetric Hausdorff distance","area bias"],
        "area_uncertainty":"Approximate 95% positional envelope from independent 1-sigma Gaussian horizontal, annotation and co-registration errors; not a universal confidence interval.",
        "note":"Metrics apply only to the supplied reference, acquisition, AOI and annotation protocol."},
      "scene_results":results,
      "acceptance_criteria":{"median_iou_min":0.70,"median_dice_min":0.80,
        "median_boundary_f1_min":0.70,"median_relative_area_error_pct_max":15.0,
        "note":"Pre-registered operational thresholds; a domain expert must approve their suitability before formal use."},
      "summary":{"scene_count":len(results),"median_iou":iou,"median_dice":dice,
        "median_boundary_f1":bf1,"median_relative_area_error_pct":area_err,
        "median_symmetric_hausdorff_m":float(np.median([x["symmetric_hausdorff_m"] for x in results if x["symmetric_hausdorff_m"] is not None])),
        "criteria_met":bool(iou>=0.70 and dice>=0.80 and bf1>=0.70 and area_err<=15.0)}}
    Path(report_path).with_name("independent-validation-report.json").write_text(json.dumps(output,indent=2)+"\n")
    print(f"Independent reference comparison completed for {len(results)} candidates")
    return output

if __name__=="__main__":
    p=Path(sys.argv[1]) if len(sys.argv)>1 else Path("build/crater-segmentation/segmentation-report.json")
    run(p)
