"""Generate exploratory Darvaza crater-boundary candidates from Sentinel-2 L2A.

No candidate is labelled a verified crater perimeter. The output reports algorithmic
sensitivity across spectral features, threshold polarity and threshold perturbations.
A separately sourced expert/reference polygon is required for independent validation.
"""
from __future__ import annotations
import json, math, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import planetary_computer
import rasterio
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform
from shapely.geometry import shape, mapping, Polygon, MultiPolygon
from shapely.ops import transform as geom_transform
from pyproj import Transformer
from pystac_client import Client
from scipy import ndimage

ROOT=Path(__file__).resolve().parents[1]
CFG=json.loads((ROOT/"config/darvaza-aoi.json").read_text())
OUT=Path(os.getenv("SEGMENTATION_OUTPUT","build/crater-segmentation"))
BBOX=CFG["bbox_wgs84"]
CENTER=CFG["center"]
DAYS_BACK=max(1,min(int(os.getenv("DAYS_BACK","730")),20000))
MAX_SCENES=max(1,min(int(os.getenv("MAX_SCENES","1000")),1000))
CLOUD_MAX=max(0,min(float(os.getenv("CLOUD_MAX","20")),100))
RES=10.0
UTM="EPSG:32640"
SEGMENTATION_VERSION="sentinel2-candidate/0.2"
CATALOG="https://planetarycomputer.microsoft.com/api/stac/v1"
PIXEL_AREA=RES*RES


def is_quality_rejection(exc: Exception) -> bool:
    """True only for scene-suitability outcomes, not transport or processing faults."""
    message = str(exc).lower()
    return (
        "no stable candidate component intersected" in message
        or "too few valid pixels for otsu threshold" in message
    )


def existing_processed_scene_ids(source_id: str, version_prefix: str) -> set[str]:
    manifest_path = os.getenv("EXISTING_MANIFEST")
    if not manifest_path:
        return set()
    path = Path(manifest_path)
    if not path.is_file():
        raise FileNotFoundError(f"EXISTING_MANIFEST does not exist: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(row.get("scene_id"))
        for row in data.get("observations", [])
        if row.get("source_id") == source_id
        and row.get("processed_at")
        and str(row.get("processing_version", "")).startswith(version_prefix)
        and row.get("scene_id")
    }

def assess_area_sensitivity(valid_pixel_pct, areas):
    values=np.asarray(areas,dtype=np.float64)
    if values.size==0 or not np.isfinite(values).all() or np.any(values<=0):
        raise ValueError("Candidate areas must be finite and positive")
    minimum=float(values.min()); maximum=float(values.max())
    median=float(np.median(values)); std=float(values.std())
    cv=std/median if median else float("inf")
    ratio=maximum/minimum if minimum else float("inf")
    diagnostics={"min_m2":round(minimum,2),"median_m2":round(median,2),"max_m2":round(maximum,2),
      "std_m2":round(std,2),"coefficient_of_variation":round(cv,4),"max_min_ratio":round(ratio,4)}
    if valid_pixel_pct<30:
        return "low_valid_pixel_coverage_do_not_use_area",None,diagnostics,"not_reported_low_valid_coverage"
    if cv>0.35 or ratio>2.0:
        return "unstable_segmentation_sensitivity_do_not_use_area",None,diagnostics,"not_reported_unstable_segmentation"
    summary={"min":round(minimum,2),"median":round(median,2),"max":round(maximum,2),"std":round(std,2)}
    return "usable_for_exploratory_comparison",summary,diagnostics,"algorithmic_sensitivity_only_not_confidence_interval"

def otsu_threshold(values):
    x=np.asarray(values,dtype=np.float64)
    x=x[np.isfinite(x)]
    if x.size<64: raise ValueError("Too few valid pixels for Otsu threshold")
    lo,hi=np.percentile(x,[1,99])
    x=x[(x>=lo)&(x<=hi)]
    hist,edges=np.histogram(x,bins=256,range=(lo,hi))
    prob=hist.astype(float)/max(1,hist.sum())
    omega=np.cumsum(prob)
    centers=(edges[:-1]+edges[1:])/2
    mean=np.cumsum(prob*centers)
    total=mean[-1]
    denom=omega*(1-omega)
    between=np.zeros_like(denom)
    ok=denom>0
    between[ok]=(total*omega[ok]-mean[ok])**2/denom[ok]
    return float(centers[int(np.argmax(between))])

def read_band(href,shape_out,transform_out,crs_out,resampling):
    arr=np.zeros(shape_out,dtype=np.float32)
    with rasterio.open(href) as src:
        reproject(source=rasterio.band(src,1),destination=arr,
          src_transform=src.transform,src_crs=src.crs,
          dst_transform=transform_out,dst_crs=crs_out,
          resampling=resampling,src_nodata=0,dst_nodata=0)
    return arr

def connected_candidate(binary,valid,seed_mask,center_rc):
    lab,n=ndimage.label(binary & valid)
    if n==0: return None
    objects=ndimage.find_objects(lab)
    cy,cx=center_rc
    candidates=[]
    for idx,sl in enumerate(objects,1):
        if sl is None: continue
        local=(lab[sl]==idx)
        area=int(local.sum())*PIXEL_AREA
        if area<400 or area>50000: continue
        yy,xx=np.where(local)
        gy=yy+sl[0].start; gx=xx+sl[1].start
        if not np.any(seed_mask[gy,gx]): continue
        dist=float(np.hypot(np.mean(gy)-cy,np.mean(gx)-cx))
        candidates.append((dist,-area,idx))
    if not candidates: return None
    chosen=min(candidates)[2]
    return lab==chosen

def vectorize(mask,transform):
    geoms=[]
    for geom,val in shapes(mask.astype("uint8"),mask=mask,transform=transform,connectivity=8):
        if val==1:
            g=shape(geom)
            if g.is_valid and not g.is_empty: geoms.append(g)
    if not geoms: return None
    from shapely.ops import unary_union
    g=unary_union(geoms)
    if g.geom_type not in {"Polygon","MultiPolygon"}: return None
    return g

def process(item):
    signed=planetary_computer.sign(item)
    for key in ("B04","B08","B11","SCL"):
        if key not in signed.assets: raise ValueError(f"Missing Sentinel-2 asset {key}")
    west,south,east,north=BBOX
    xs,ys=transform("EPSG:4326",UTM,[west,east],[south,north])
    left,right=min(xs),max(xs); bottom,top=min(ys),max(ys)
    width=int(math.ceil((right-left)/RES)); height=int(math.ceil((top-bottom)/RES))
    tr=from_origin(left,top,RES,RES); shp=(height,width)
    red=read_band(signed.assets["B04"].href,shp,tr,UTM,Resampling.bilinear)/10000.0
    nir=read_band(signed.assets["B08"].href,shp,tr,UTM,Resampling.bilinear)/10000.0
    swir=read_band(signed.assets["B11"].href,shp,tr,UTM,Resampling.bilinear)/10000.0
    scl=read_band(signed.assets["SCL"].href,shp,tr,UTM,Resampling.nearest).astype(np.uint8)
    valid=(red>0)&(nir>0)&(swir>0)&(~np.isin(scl,[0,1,3,8,9,10,11]))
    ndvi=np.divide(nir-red,nir+red,out=np.full(shp,np.nan,np.float32),where=(nir+red)>1e-6)
    ndmi=np.divide(nir-swir,nir+swir,out=np.full(shp,np.nan,np.float32),where=(nir+swir)>1e-6)
    # Centre and search region are transformed into the fixed UTM grid.
    cx,cy=transform("EPSG:4326",UTM,[CENTER["longitude"]],[CENTER["latitude"]])
    cc=int((cx[0]-left)/RES); cr=int((top-cy[0])/RES)
    yy,xx=np.ogrid[:height,:width]
    dist=np.hypot((xx-cc)*RES,(yy-cr)*RES)
    search=dist<=220.0
    seed=dist<=120.0
    common=valid & search
    features={"ndvi":ndvi,"ndmi":ndmi,"swir1_reflectance":swir,"nir_reflectance":nir}
    candidates=[]; polygons=[]; mask_stack=[]
    OUT.mkdir(parents=True,exist_ok=True)
    scene_dir=OUT/item.id; scene_dir.mkdir(parents=True,exist_ok=True)
    for name,feature in features.items():
        finite=common&np.isfinite(feature)
        if finite.sum()<64: continue
        threshold=otsu_threshold(feature[finite])
        spread=float(np.nanstd(feature[finite]))
        for polarity in ("below","above"):
            for delta in (-0.5,0.0,0.5):
                t=threshold+delta*spread
                raw=(feature<=t) if polarity=="below" else (feature>=t)
                raw &= finite
                raw=ndimage.binary_closing(raw,structure=np.ones((3,3)))
                chosen=connected_candidate(raw,finite,seed,(cr,cc))
                if chosen is None: continue
                area=float(chosen.sum()*PIXEL_AREA)
                geom=vectorize(chosen,tr)
                if geom is None: continue
                tag=f"{name}_{polarity}_{delta:+.1f}".replace("+","p").replace("-","m").replace(".","")
                mask_path=scene_dir/f"{tag}.tif"
                profile={"driver":"GTiff","height":height,"width":width,"count":1,"dtype":"uint8","crs":UTM,"transform":tr,"nodata":0,"compress":"deflate"}
                with rasterio.open(mask_path,"w",**profile) as ds:
                    ds.write(chosen.astype("uint8"),1)
                    ds.update_tags(scientific_status="candidate_not_verified",method=name,threshold=round(t,6),polarity=polarity,threshold_delta_std=delta)
                candidates.append({"id":tag,"feature":name,"polarity":polarity,"threshold":round(t,7),"threshold_delta_std":delta,"area_m2":round(area,2),"mask":mask_path.name})
                polygons.append({"type":"Feature","properties":{"candidate_id":tag,"scientific_status":"candidate_not_verified","area_m2":round(area,2),"feature":name,"polarity":polarity,"threshold":round(t,7)},"geometry":mapping(geom)})
                mask_stack.append(chosen)
    if not candidates: raise RuntimeError("No stable candidate component intersected the 120 m centre seed zone; no area is reported.")
    areas=np.array([x["area_m2"] for x in candidates],dtype=float)
    # This range is algorithmic sensitivity only, not a statistical CI or total uncertainty.
    to_wgs84=Transformer.from_crs(UTM,"EPSG:4326",always_xy=True).transform
    for feature in polygons:
        feature["geometry"]=mapping(geom_transform(to_wgs84,shape(feature["geometry"])))
    geo={"type":"FeatureCollection","name":"Darvaza exploratory segmentation candidates","features":polygons,"crs":{"type":"name","properties":{"name":"EPSG:4326"}}}
    (scene_dir/"candidate-boundaries.geojson").write_text(json.dumps(geo,indent=2)+"\n")
    consensus=np.mean(np.stack(mask_stack),axis=0)
    agreement=(consensus>=0.5)
    with rasterio.open(scene_dir/"candidate-consensus.tif","w",driver="GTiff",height=height,width=width,count=1,dtype="float32",crs=UTM,transform=tr,nodata=-9999,compress="deflate") as ds:
        ds.write(np.where(common,consensus,-9999).astype("float32"),1)
        ds.update_tags(scientific_status="algorithmic_consensus_not_probability",candidate_count=len(mask_stack))
    r0=max(0,cr-int(350/RES)); r1=min(height,cr+int(350/RES)+1)
    c0=max(0,cc-int(350/RES)); c1=min(width,cc+int(350/RES)+1)
    display=np.where(common[r0:r1,c0:c1],swir[r0:r1,c0:c1],np.nan)
    lo,hi=np.nanpercentile(display,[2,98]) if np.isfinite(display).any() else (0.0,1.0)
    fig,ax=plt.subplots(figsize=(7,6),dpi=150)
    ax.imshow(display,cmap="gray",vmin=float(lo),vmax=float(hi))
    ax.contour(agreement[r0:r1,c0:c1].astype(float),levels=[.5],colors=["red"],linewidths=1.0)
    ax.set_title("Darvaza candidate consensus — NOT VERIFIED")
    ax.set_axis_off(); fig.tight_layout(); fig.savefig(scene_dir/"candidate-preview.png"); plt.close(fig)
    valid_pct=round(float(common.sum()/max(1,search.sum())*100),2)
    scl_values,scl_counts=np.unique(scl[search],return_counts=True)
    scl_distribution={str(int(k)):int(v) for k,v in zip(scl_values,scl_counts)}
    quality,sensitivity,area_diagnostics,area_status=assess_area_sensitivity(valid_pct,areas)
    return {"scene_id":item.id,"acquired_at":item.datetime.isoformat(),"cloud_cover_pct":item.properties.get("eo:cloud_cover"),
      "crs":UTM,"resolution_m":RES,"input_bands":["B04","B08","B11","SCL"],
      "valid_pixel_pct":valid_pct,"scl_class_counts_in_search_zone":scl_distribution,"candidate_quality_status":quality,
      "candidate_count":len(candidates),"candidate_area_sensitivity_m2":sensitivity,
      "candidate_area_diagnostics":area_diagnostics,"area_uncertainty_status":area_status,
      "reference_validation_status":"pending_external_independent_reference",
      "assets":{"geojson":str((scene_dir/"candidate-boundaries.geojson").relative_to(OUT)),"consensus":str((scene_dir/"candidate-consensus.tif").relative_to(OUT)),"preview":str((scene_dir/"candidate-preview.png").relative_to(OUT))},
      "candidates":candidates}

def main():
    # Create the report directory even when no scenes are found or every scene is rejected.
    OUT.mkdir(parents=True, exist_ok=True)
    end=datetime.now(timezone.utc); start=end-timedelta(days=DAYS_BACK)
    catalog=Client.open(CATALOG,modifier=planetary_computer.sign_inplace)
    search=catalog.search(collections=["sentinel-2-l2a"],bbox=BBOX,datetime=f"{start.date()}/{end.date()}",
      query={"eo:cloud_cover":{"lt":CLOUD_MAX}},limit=500)
    # Retry transient STAC 429/5xx and service-unavailable responses. Never
    # turn a provider outage into a false empty-scene success.
    discovered_items = None
    last_error = None
    for attempt in range(5):
        try:
            discovered_items = list(search.items())
            break
        except Exception as exc:
            message = str(exc).lower()
            transient = any(token in message for token in (
                "service is unavailable", "temporarily unavailable",
                "too many requests", "429", "500", "502", "503", "504",
                "gateway timeout", "timed out", "connection reset",
                "connection aborted", "remote end closed"
            ))
            if not transient:
                raise
            last_error = exc
            if attempt == 4:
                print(f"Sentinel-2 STAC remained unavailable after 5 attempts: {exc}")
                break
            delay = min(30, 3 * (2 ** attempt))
            print(f"Transient Sentinel-2 STAC error (attempt {attempt + 1}/5): {exc}; retrying in {delay}s")
            import time
            time.sleep(delay)
            # Recreate pagination after a partial page read failure.
            search = catalog.search(collections=["sentinel-2-l2a"],bbox=BBOX,datetime=f"{start.date()}/{end.date()}",
              query={"eo:cloud_cover":{"lt":CLOUD_MAX}},limit=500)
    if discovered_items is None:
        # Preserve the canonical historical candidate archive and allow the
        # downstream temporal-pair stage to work from already published scenes.
        # This is NOT an empty-scene success: the outage is explicit in the report.
        report={"generated_at":end.isoformat(),"collection":"sentinel-2-l2a","aoi":CFG["name"],
          "method":"Sentinel-2 L2A spectral feature threshold ensemble; connected components constrained to a central search zone",
          "processing_version":SEGMENTATION_VERSION,"processed_count":0,"failed_count":0,
          "quality_rejected_count":0,"results":[],"failures":[],
          "discovery_status":"temporarily_unavailable_after_retries",
          "discovery_error":f"{type(last_error).__name__}: {str(last_error)[:500]}",
          "scientific_status":"exploratory_candidates_not_verified",
          "limitations":["Sentinel-2 STAC discovery was unavailable after five attempts; no new scenes were acquired in this run.",
            "Previously published historical candidate scenes are preserved and may still be used for dated exploratory comparisons.",
            "This outage report is not evidence that no Sentinel-2 scenes exist.",
            "No candidate is a verified crater boundary."]}
        (OUT/"segmentation-report.json").write_text(json.dumps(report,indent=2)+"\n")
        print("SENTINEL-2 DISCOVERY UNAVAILABLE: preserved historical archive; downstream historical comparisons may continue.")
        return
    discovered=sorted(discovered_items,key=lambda x:x.datetime or datetime.min.replace(tzinfo=timezone.utc),reverse=True)
    existing = existing_processed_scene_ids("sentinel-2-l2a", "sentinel2-candidate/")
    # Also use the accumulated candidate-scene history as the authoritative
    # idempotency index for this product family.
    manifest_path = os.getenv("EXISTING_MANIFEST")
    if manifest_path and Path(manifest_path).is_file():
        existing_data=json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        series=(existing_data.get("time_series") or {}).get("crater_segmentation") or {}
        existing.update(str(row.get("scene_id")) for row in series.get("candidate_scenes",[]) if row.get("scene_id"))
        # Cache suitability rejections only for the exact algorithm version.
        existing.update(
            str(row.get("scene_id"))
            for row in series.get("quality_rejections", [])
            if row.get("scene_id") and row.get("processing_version") == SEGMENTATION_VERSION
        )
    items=[]; seen=set()
    for item in discovered:
        if item.datetime is None or item.id in existing: continue
        key=(item.id,item.datetime.isoformat())
        if key in seen: continue
        seen.add(key)
        items.append(item)
        if len(items)>=MAX_SCENES: break
    if not items:
        report={"generated_at":end.isoformat(),"collection":"sentinel-2-l2a","aoi":CFG["name"],
          "method":"Sentinel-2 L2A spectral feature threshold ensemble; connected components constrained to a central search zone",
          "processing_version":SEGMENTATION_VERSION,"processed_count":0,"failed_count":0,
          "quality_rejected_count":0,"results":[],"failures":[],
          "discovery_status":"success_no_unprocessed_scenes",
          "scientific_status":"exploratory_candidates_not_verified",
          "limitations":["STAC discovery succeeded, but no unprocessed Sentinel-2 L2A scenes were found in the requested lookback window.",
            "Previously published historical candidate scenes remain available for temporal comparisons.",
            "No candidate is a verified crater boundary."]}
        (OUT/"segmentation-report.json").write_text(json.dumps(report,indent=2)+"\n")
        print("NO NEW SENTINEL-2 SCENES: candidate masks already exist for this lookback window.")
        return
    results=[]; failures=[]; quality_rejections=[]
    for item in items:
        try:
            row=process(item); results.append(row); print(f"OK segmentation candidates: {item.id} ({row['candidate_count']})")
        except Exception as exc:
            detail=f"{type(exc).__name__}: {str(exc)[:240]}"
            if is_quality_rejection(exc):
                quality_rejections.append({
                    "scene_id":item.id,
                    "acquired_at":item.datetime.isoformat(),
                    "cloud_cover_pct":item.properties.get("eo:cloud_cover"),
                    "processing_version":SEGMENTATION_VERSION,
                    "reason":detail
                })
                print(f"QUALITY REJECTED {item.id}: {str(exc)[:180]}")
            else:
                failures.append({"scene_id":item.id,"error":detail})
                print(f"PROCESSING FAILURE {item.id}: {detail[:180]}")
    report={"generated_at":end.isoformat(),"collection":"sentinel-2-l2a","aoi":CFG["name"],
      "method":"Sentinel-2 L2A spectral feature threshold ensemble; connected components constrained to a central search zone",
      "processing_version":SEGMENTATION_VERSION,
      "processed_count":len(results),"failed_count":len(failures),
      "quality_rejected_count":len(quality_rejections),
      "results":results,"failures":failures,"quality_rejections":quality_rejections,
      "scientific_status":"exploratory_candidates_not_verified",
      "limitations":["Sentinel-2 has no thermal band; no flame/crater-core temperature is inferred.",
       "The centre and 220 m search radius are approximate and can bias component selection.",
       "The 20 m B11/SCL bands are resampled to a 10 m output grid; this does not create 10 m SWIR information.",
       "Area min/median/max/std describe sensitivity to algorithm and thresholds only, not a confidence interval.",
       "Independent validation requires a separately acquired high-resolution reference polygon and independent annotation."]}
    (OUT/"segmentation-report.json").write_text(json.dumps(report,indent=2)+"\n")
    if not results and failures:
        raise RuntimeError("No Sentinel-2 scene yielded usable candidates and unexpected processing failures occurred")
    if not results:
        print(f"NO USABLE SENTINEL-2 CANDIDATES: {len(quality_rejections)} scenes rejected by suitability screening; existing published candidates are preserved.")
        return
    print(f"REPORT: {len(results)} scenes, {sum(x['candidate_count'] for x in results)} candidates, {len(quality_rejections)} suitability rejections; no validated boundary")
if __name__=="__main__": main()
