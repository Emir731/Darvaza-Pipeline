"""Publish exploratory crater segmentation candidates without claiming validation."""
from __future__ import annotations
import argparse,json,shutil
from pathlib import Path
from datetime import datetime,timezone
import numpy as np
import rasterio
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from rasterio.shutil import copy as rio_copy
from rasterio.warp import reproject, Resampling
from pyproj import Transformer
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
def matched_pairs(scenes):
    # Compare one best-quality scene per tile, calendar month and year.
    # Exact day/hour matching is too strict for a 5-day Sentinel-2 revisit and
    # incorrectly produced zero historical pairs for otherwise usable archives.
    from collections import defaultdict
    buckets=defaultdict(lambda: defaultdict(list))
    for row in scenes:
        try:
            dt=datetime.fromisoformat(str(row["acquired_at"]).replace("Z","+00:00"))
        except (KeyError,TypeError,ValueError):
            continue
        from crater_temporal_pairs import sentinel2_tile
        tile=sentinel2_tile(str(row.get("scene_id") or ""))
        buckets[(tile,dt.month)][dt.year].append(row)
    found=[]
    for (tile,month),year_groups in buckets.items():
        annual=[]
        for year,rows in year_groups.items():
            def quality_key(row):
                status=row.get("candidate_quality_status")
                try: cloud=float(row.get("cloud_cover_pct"))
                except (TypeError,ValueError): cloud=100.0
                try: valid=float(row.get("valid_pixel_pct") or 0)
                except (TypeError,ValueError): valid=0.0
                return (status!="usable_for_exploratory_comparison",cloud,-valid,str(row.get("acquired_at") or ""))
            annual.append((year,min(rows,key=quality_key)))
        annual.sort(key=lambda item:item[0])
        for (year_a,before),(year_b,after) in zip(annual,annual[1:]):
            if year_a==year_b: continue
            found.append((before,after,"same_calendar_month_across_years",month,year_b-year_a,tile))
    return sorted(found,key=lambda pair:(pair[0]["acquired_at"],pair[1]["acquired_at"]))

def publish_candidate_differences(scenes,manifest,source_dir,asset_dir):
    pairs=[]; change_dir=asset_dir/"change";change_dir.mkdir(parents=True,exist_ok=True)
    for before,after,basis,month,year_gap,tile in matched_pairs(scenes):
        # asset_dir contains the previously published archive plus this run's new scenes.
        # Use it so comparisons span multiple workflow runs, not only scenes processed today.
        def consensus_name(row):
            assets=row.get("assets") or {}
            if isinstance(assets,dict):
                value=assets.get("consensus")
                if value: return Path(value).name
            if isinstance(assets,list):
                for asset in assets:
                    if str(asset.get("title") or asset.get("href") or "").endswith("candidate-consensus.tif"):
                        return Path(asset.get("href") or asset.get("title")).name
            return "candidate-consensus.tif"
        before_path=asset_dir/before["scene_id"]/consensus_name(before)
        after_path=asset_dir/after["scene_id"]/consensus_name(after)
        if not before_path.is_file() or not after_path.is_file(): continue
        with rasterio.open(before_path) as bds:
            b=bds.read(1).astype(np.float32);bt=bds.transform;bc=bds.crs;bn=bds.nodata
        with rasterio.open(after_path) as ads:
            a=ads.read(1).astype(np.float32);at=ads.transform;ac=ads.crs;an=ads.nodata
        # Scene rasters can have different crops or grids. Reproject the later
        # candidate score onto the earlier scene's grid before comparing.
        aligned=np.full(b.shape,np.nan,dtype=np.float32)
        reproject(
            source=a,destination=aligned,
            src_transform=at,src_crs=ac,src_nodata=an,
            dst_transform=bt,dst_crs=bc,dst_nodata=np.nan,
            resampling=Resampling.nearest,
        )
        before_valid=np.isfinite(b)
        if bn is not None: before_valid &= b!=bn
        after_valid=np.isfinite(aligned)
        valid=before_valid&after_valid
        overlap_pixels=int(valid.sum())
        smaller_footprint=max(1,min(int(before_valid.sum()),int(after_valid.sum())))
        overlap_pct=overlap_pixels/smaller_footprint*100.0
        if overlap_pixels<100 or overlap_pct<20: continue
        delta=aligned-b
        # Focus the map preview on a 3 km square around the documented crater reference point.
        cfg=json.loads((Path(__file__).resolve().parents[1]/"config/darvaza-aoi.json").read_text())
        center=cfg["center"]
        x,y=Transformer.from_crs("EPSG:4326",bc,always_xy=True).transform(58.43933,40.25258)
        col=int((x-bt.c)/bt.a);row=int((y-bt.f)/bt.e)
        radius=max(1,int(1500/abs(bt.a)))
        c0=max(0,col-radius);c1=min(b.shape[1],col+radius)
        r0=max(0,row-radius);r1=min(b.shape[0],row+radius)
        dv=delta[r0:r1,c0:c1];vm=valid[r0:r1,c0:c1]
        if not vm.any(): continue
        stamp_b=datetime.fromisoformat(before["acquired_at"].replace("Z","+00:00"))
        stamp_a=datetime.fromisoformat(after["acquired_at"].replace("Z","+00:00"))
        stem=f"crater_candidate_{stamp_b.strftime('%Y%m%dT%H%M%S')}_{stamp_a.strftime('%Y%m%dT%H%M%S')}"
        cog=change_dir/(stem+"_delta.tif");raw=cog.with_name(cog.stem+"_raw.tif")
        profile={"driver":"GTiff","height":delta.shape[0],"width":delta.shape[1],"count":1,
                 "dtype":"float32","crs":bc,"transform":bt,"nodata":-9999.0,
                 "compress":"deflate","tiled":True}
        try:
            with rasterio.open(raw,"w",**profile) as ds:
                ds.write(np.where(valid,delta,-9999.0).astype("float32"),1)
                ds.update_tags(product="CRATER_CANDIDATE_CONSENSUS_DIFFERENCE",
                    scientific_status="exploratory_candidates_not_verified",
                    interpretation="Algorithmic consensus-mask difference; not measured crater-rim displacement.")
            rio_copy(raw,cog,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="NEAREST")
        finally: raw.unlink(missing_ok=True)
        png=change_dir/(stem+"_delta.png")
        # Transparent data-only preview: map labels, legends and attribution belong
        # to the UI. Preserve the exact crop bounds for georeferenced display.
        rgba=matplotlib.colormaps["RdBu_r"]((np.clip(dv,-1,1)+1.0)/2.0)
        rgba[...,3]=np.where(vm,0.92,0.0)
        plt.imsave(png,rgba)
        before_png=change_dir/(stem+"_before.png")
        after_png=change_dir/(stem+"_after.png")
        joint=np.concatenate([b[valid],aligned[valid]])
        vmin=float(np.nanpercentile(joint,2));vmax=float(np.nanpercentile(joint,98))
        if vmax<=vmin: vmax=vmin+1.0
        source_norm=matplotlib.colors.Normalize(vmin=vmin,vmax=vmax,clip=True)
        source_cmap=matplotlib.colormaps["viridis"]
        for values,path in ((b,before_png),(aligned,after_png)):
            view=values[r0:r1,c0:c1]
            source_rgba=source_cmap(source_norm(np.nan_to_num(view,nan=vmin)))
            source_rgba[...,3]=np.where(vm,0.92,0.0)
            plt.imsave(path,source_rgba)
        from rasterio.windows import Window, transform as window_transform
        from rasterio.transform import array_bounds
        from rasterio.warp import transform_bounds
        crop_transform=window_transform(Window(c0,r0,c1-c0,r1-r0),bt)
        west,south,east,north=array_bounds(dv.shape[0],dv.shape[1],crop_transform)
        preview_bounds=transform_bounds(bc,"EPSG:4326",west,south,east,north,densify_pts=21)
        delta_mean=float(np.mean(dv[vm]))
        pair={"id":stem,"product":"crater_morphology","label":"Experimental candidate-consensus difference",
          "before_scene_id":before["scene_id"],"after_scene_id":after["scene_id"],
          "before_date":stamp_b.date().isoformat(),"after_date":stamp_a.date().isoformat(),
          "before_acquired_at":before["acquired_at"],"after_acquired_at":after["acquired_at"],
          "resolution_m":abs(float(bt.a)),"common_valid_pixel_pct":round(float(overlap_pct),2),
          "mean_delta":round(delta_mean,5),"units":"candidate consensus score",
          "positive_change_pct":round(float((dv[vm]>0.05).mean()*100),2),
          "negative_change_pct":round(float((dv[vm]<-0.05).mean()*100),2),
          "change_method":"experimental_candidate_consensus_difference",
          "comparison_basis":basis,"comparison_month":month,"year_gap":year_gap,"tile":tile,
          "scientific_status":"exploratory_candidates_not_verified",
          "spatial_extent":"3 km x 3 km preview around Darvaza reference point",
          "spatial_change_summary":{"units":"candidate consensus score","spatial_extent":"3 km x 3 km preview",
            "interpretation":"Change in algorithmic candidate consensus only; not physical crater growth or boundary displacement."},
          "preview_bounds_wgs84":[float(v) for v in preview_bounds],
          "assets":{"delta":"assets/crater-segmentation/change/"+cog.name,
                    "before_preview":"assets/crater-segmentation/change/"+before_png.name,
                    "after_preview":"assets/crater-segmentation/change/"+after_png.name,
                    "delta_preview":"assets/crater-segmentation/change/"+png.name},
          "preview":"assets/crater-segmentation/change/"+png.name}
        pairs.append(pair)
        if len(pairs)>=250: break
    manifest.setdefault("change_products",[])
    manifest.setdefault("before_after_pairs",[])
    for pair in pairs:
        manifest["change_products"]=[x for x in manifest["change_products"] if x.get("id")!=pair["id"]]+[pair]
        manifest["before_after_pairs"]=[x for x in manifest["before_after_pairs"] if x.get("id")!=pair["id"]]+[pair]
    return pairs

pairs=publish_candidate_differences(candidate_scenes,manifest,a.source_dir,a.asset_dir)
manifest["generated_at"]=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
a.manifest.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
print(f"Published {len(published)} candidate scenes and {len(pairs)} experimental candidate-difference pairs; validated boundary remains unavailable")
