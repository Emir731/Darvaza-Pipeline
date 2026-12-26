# Full-archive marker commit: rebuild historical Darvaza products from the oldest available source records.
# Full-archive backfill publishes before, after and delta previews for every supported raster pair.
#!/usr/bin/env python3
"""Publish same-sensor Darvaza change rasters into the canonical manifest."""
from __future__ import annotations
import argparse,json,shutil
from datetime import datetime,timezone
from pathlib import Path

def publish(manifest_path:Path,report_path:Path,source_dir:Path,asset_dir:Path,asset_prefix:str):
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    report=json.loads(report_path.read_text(encoding="utf-8"))
    manifest.setdefault("change_products",[])
    manifest.setdefault("before_after_pairs",[])
    asset_dir.mkdir(parents=True,exist_ok=True)
    published=[]
    for pair in report.get("pairs",[]):
        pair_id=pair["id"]
        copied={}
        for role,filename in pair.get("files",{}).items():
            src=source_dir/filename
            if not src.is_file(): raise FileNotFoundError(src)
            name=f"{pair_id}_{role}.tif"
            shutil.copy2(src,asset_dir/name)
            copied[role]=f"{asset_prefix}/{name}"
        assets={**(pair.get("assets") or {}),**copied}
        preview_name=f"{pair_id}_delta_preview.png"
        if pair.get("preview"):
            preview_src=source_dir/pair["preview"]
            if not preview_src.is_file(): raise FileNotFoundError(preview_src)
            shutil.copy2(preview_src,asset_dir/preview_name)
            assets["delta_preview"]=f"{asset_prefix}/{preview_name}"
        for field,suffix in (("before_preview","before"),("after_preview","after")):
            source_name=pair.get(field)
            if source_name:
                source_preview=source_dir/source_name
                if not source_preview.is_file(): raise FileNotFoundError(source_preview)
                target_name=f"{pair_id}_{suffix}_preview.png"
                shutil.copy2(source_preview,asset_dir/target_name)
                assets[field]=f"{asset_prefix}/{target_name}"
        record={**pair,"assets":assets,
          "pipeline_repository":"https://github.com/Emir731/Darvaza-Pipeline",
          "processing_version":"darvaza-same-sensor-change/0.1",
          "published_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z")}
        manifest["change_products"]=[x for x in manifest["change_products"] if x.get("id")!=pair_id]+[record]
        manifest["before_after_pairs"]=[x for x in manifest["before_after_pairs"] if x.get("id")!=pair_id]+[record]
        published.append(pair_id)
    manifest["generated_at"]=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
    manifest_path.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    result={"published_pairs":len(published),"pair_ids":published,"skipped":len(report.get("skipped",[]))}
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if report.get("pair_count",0)>0 and not published: raise RuntimeError("No Darvaza comparison pair was published")
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--manifest",type=Path,default=Path("build/manifest.json"))
    p.add_argument("--report",type=Path,default=Path("build/module-backups/darvaza/change/raster-pairs-report.json"))
    p.add_argument("--source-dir",type=Path,default=Path("build/module-backups/darvaza/change"))
    p.add_argument("--asset-dir",type=Path,default=Path("build/assets/darvaza-change"))
    p.add_argument("--asset-prefix",default="assets/darvaza-change")
    a=p.parse_args()
    publish(a.manifest,a.report,a.source_dir,a.asset_dir,a.asset_prefix)
