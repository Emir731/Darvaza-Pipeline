"""Publish validated Sentinel-1 RTC COGs and provenance into the site manifest."""
from __future__ import annotations
import argparse,json,shutil
from pathlib import Path
from datetime import datetime,timezone
p=argparse.ArgumentParser()
p.add_argument("--manifest",type=Path,required=True)
p.add_argument("--report",type=Path,required=True)
p.add_argument("--source-dir",type=Path,required=True)
p.add_argument("--asset-dir",type=Path,required=True)
a=p.parse_args()
manifest=json.loads(a.manifest.read_text())
report=json.loads(a.report.read_text())
source=next((x for x in manifest["sources"] if x["id"]=="sentinel-1-rtc"),None)
if source is None:
    source={"id":"sentinel-1-rtc","name":"Sentinel-1 RTC","provider":"ESA / Microsoft Planetary Computer","instrument":"C-SAR VV/VH","product_family":"Radiometric Terrain Corrected backscatter COG","sensing":"sar","has_thermal_band":False,"auth_method":"Public Planetary Computer STAC with signed asset URLs","repository_url":"https://planetarycomputer.microsoft.com/dataset/sentinel-1-rtc","status":"pending","last_checked":None,"last_successful_acquisition":None,"scene_count":None}
    manifest["sources"].append(source)
published=[]
for row in report["results"]:
    scene_dir=a.source_dir/row["scene_id"]
    assets=[]
    for key,product in row["products"].items():
        for kind in ("cog","preview"):
            rel=Path(product[kind])
            src=scene_dir/rel.name
            if not src.is_file(): raise SystemExit(f"Missing RTC product: {src}")
            dest=a.asset_dir/row["scene_id"]/src.name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(src,dest)
            assets.append({"id":f"{row['scene_id']}-{key}-{kind}","role":"cog" if kind=="cog" else "preview",
              "href":dest.relative_to(a.manifest.parent).as_posix(),"media_type":"image/tiff; application=geotiff" if kind=="cog" else "image/png",
              "title":f"Sentinel-1 RTC {key} {kind}"})
    obs={
      "id":f"sentinel-1-rtc:{row['scene_id']}","source_id":"sentinel-1-rtc","scene_id":row["scene_id"],
      "acquired_at":row["acquired_at"],"processed_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
      "processing_version":"darvaza-s1-rtc/0.1","cloud_cover_pct":None,"valid_pixel_pct":row["valid_pixel_pct"],
      "crs":row["crs"],"resolution_m":row["resolution_m"],
      "quality_flags":[{"code":"UPSTREAM_RTC","severity":"info","message":"Input is an upstream radiometric terrain-corrected RTC product; local processing clips and derives backscatter summaries."},
       {"code":"EXPLORATORY_NOT_INDEPENDENTLY_VALIDATED","severity":"warning","message":"Not independently validated; not a crater boundary or temperature measurement."}],
      "assets":assets,
      "provenance":{"pipeline_repository":"https://github.com/Emir731/Darvaza-Pipeline","commit_sha":None,"run_id":None,
       "processing_version":"darvaza-s1-rtc/0.1","input_scene_ids":[row["scene_id"]],
       "software":[{"name":"rasterio"},{"name":"numpy"},{"name":"planetary-computer"}],
       "published_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z")}
    }
    manifest["observations"]=[x for x in manifest["observations"] if x["id"]!=obs["id"]]+[obs]
    published.append(obs["id"])
source.update({"status":"healthy","last_checked":report["generated_at"],"last_successful_acquisition":max(x["acquired_at"] for x in report["results"]),"scene_count":len(report["results"])})
manifest["pipeline_runs"].append({"id":"sentinel1-rtc-"+report["generated_at"],"source_id":"sentinel-1-rtc",
 "started_at":report["generated_at"],"finished_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),
 "status":"partial" if report["failed_count"] else "success","stage_reached":"rtc_raster_validation",
 "scenes_discovered":len(report["results"])+report["failed_count"],"scenes_published":len(published),
 "processing_version":"darvaza-s1-rtc/0.1","errors":report["failures"]})
a.manifest.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n")
print(json.dumps({"published_count":len(published),"failed_count":report["failed_count"]},indent=2))
