"""Download only historical crater-consensus rasters needed for temporal comparisons."""
from __future__ import annotations
import json
import os
import shutil
from pathlib import Path
from huggingface_hub import hf_hub_download

manifest_path = Path(os.getenv("MANIFEST_PATH", "central-data/manifest.json"))
output = Path(os.getenv("CRATER_ASSET_DIR", "central-data/assets/crater-segmentation"))
token = os.getenv("HF_TOKEN")
if not token:
    raise RuntimeError("HF_TOKEN is required to retrieve the canonical dataset assets.")

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
series = (manifest.get("time_series") or {}).get("crater_segmentation") or {}
scenes = series.get("candidate_scenes") or []
downloaded = 0
missing = []

for row in scenes:
    scene_id = str(row.get("scene_id") or "")
    if not scene_id:
        continue
    assets = row.get("assets") or []
    href = None
    if isinstance(assets, dict):
        href = assets.get("consensus")
    elif isinstance(assets, list):
        for asset in assets:
            candidate = str(asset.get("href") or asset.get("title") or "")
            if candidate.endswith("candidate-consensus.tif"):
                href = candidate
                break
    if not href:
        missing.append({"scene_id": scene_id, "reason": "candidate-consensus asset not listed"})
        continue

    target = output / scene_id / "candidate-consensus.tif"
    if target.is_file() and target.stat().st_size > 0:
        continue
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        cached = hf_hub_download(
            repo_id="drake31/darvaza-watch-data",
            repo_type="dataset",
            filename=str(href),
            token=token,
        )
        shutil.copy2(cached, target)
        if target.stat().st_size <= 0:
            raise RuntimeError("Downloaded consensus raster is empty")
        downloaded += 1
    except Exception as exc:
        missing.append({"scene_id": scene_id, "href": href,
                        "reason": f"{type(exc).__name__}: {str(exc)[:180]}"})

report = {
    "scene_count": len(scenes),
    "downloaded_count": downloaded,
    "available_count": sum(
        1 for row in scenes
        if (output / str(row.get("scene_id") or "") / "candidate-consensus.tif").is_file()
    ),
    "missing_count": len(missing),
    "missing": missing,
}
(output / "historical-consensus-download-report.json").write_text(
    json.dumps(report, indent=2) + "\\n", encoding="utf-8"
)
print(json.dumps(report, indent=2))
if scenes and missing:
    raise RuntimeError(f"{len(missing)} historical crater consensus assets could not be retrieved")
