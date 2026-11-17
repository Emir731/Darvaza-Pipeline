"""Publish successfully processed Landsat previews and COGs to the website data repo."""
from __future__ import annotations

import argparse
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_manifest import validate

VERSION = "landsat-mndwi/0.1"


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")


def publish(manifest_path: Path, report_path: Path, source_dir: Path, asset_dir: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    generated_at = report.get("generated_at")
    if not generated_at:
        raise ValueError("Processing report has no generated_at timestamp")
    observations = manifest.get("observations", [])
    by_scene = {
        (obs.get("source_id"), obs.get("scene_id")): obs
        for obs in observations
    }

    asset_dir.mkdir(parents=True, exist_ok=True)
    published, unmatched = [], []
    for result in report.get("results", []):
        scene_id = result.get("scene_id")
        obs = by_scene.get(("landsat-c2-l2", scene_id))
        if obs is None:
            unmatched.append(scene_id)
            continue

        cog_name = result.get("cog")
        preview_name = result.get("preview")
        if not cog_name or not preview_name:
            raise ValueError(f"Missing COG/preview name for {scene_id}")
        source_cog = source_dir / cog_name
        source_preview = source_dir / preview_name
        if not source_cog.is_file() or not source_preview.is_file():
            raise FileNotFoundError(f"Raster or preview missing for {scene_id}")

        stem = safe_name(scene_id)
        final_cog = f"{stem}_mndwi_cog.tif"
        final_preview = f"{stem}_mndwi_preview.png"
        shutil.copy2(source_cog, asset_dir / final_cog)
        shutil.copy2(source_preview, asset_dir / final_preview)

        obs["processed_at"] = generated_at
        obs["processing_version"] = VERSION
        obs["valid_pixel_pct"] = float(result["valid_pixel_pct"])
        obs["quality_flags"] = [
            flag for flag in obs.get("quality_flags", [])
            if flag.get("code") != "DISCOVERY_ONLY"
        ]
        obs["quality_flags"].extend([
            {
                "code": "QA_PIXEL_SCREENED",
                "severity": "info",
                "message": "Landsat Collection 2 QA_PIXEL bits 0-5 were excluded from the MNDWI calculation.",
            },
            {
                "code": "MNDWI_EXPLORATORY_NOT_VALIDATED",
                "severity": "warning",
                "message": "Exploratory spectral index only; not a crater boundary, temperature estimate, or validated change measurement.",
            },
        ])
        assets = [
            asset for asset in obs.get("assets", [])
            if asset.get("role") not in {"preview", "cog"}
        ]
        assets.extend([
            {
                "id": f"{scene_id}-mndwi-preview",
                "role": "preview",
                "href": f"assets/landsat-processing/{final_preview}",
                "media_type": "image/png",
                "title": f"Exploratory MNDWI preview · {result.get('acquired_at', '')[:10]}",
            },
            {
                "id": f"{scene_id}-mndwi-cog",
                "role": "cog",
                "href": f"assets/landsat-processing/{final_cog}",
                "media_type": "image/tiff; application=geotiff; profile=cloud-optimized",
                "title": "Cloud Optimized GeoTIFF · exploratory MNDWI",
            },
        ])
        obs["assets"] = assets
        provenance = obs.setdefault("provenance", {})
        provenance["processing_version"] = VERSION
        provenance["published_at"] = generated_at
        published.append(scene_id)

    if not published:
        raise RuntimeError(
            "No processed scenes matched the current public manifest; refusing to publish an empty update."
        )

    run_time = datetime.now(timezone.utc).isoformat()
    errors = [
        {
            "stage": "raster_processing",
            "message": f"Unmatched in central manifest: {scene_id}",
            "scene_id": scene_id,
        }
        for scene_id in unmatched
    ]
    manifest.setdefault("pipeline_runs", []).append({
        "id": f"landsat-mndwi-{run_time.replace(':', '').replace('-', '')}",
        "source_id": "landsat-c2-l2",
        "started_at": generated_at,
        "finished_at": run_time,
        "status": "partial" if report.get("failed_count", 0) or unmatched else "success",
        "stage_reached": "raster_processing",
        "scenes_discovered": int(report.get("selected_count", len(report.get("results", [])))),
        "scenes_published": len(published),
        "processing_version": VERSION,
        "errors": errors + [
            {
                "stage": "raster_processing",
                "message": str(failure.get("error", "Processing failed")),
                "scene_id": failure.get("scene_id"),
            }
            for failure in report.get("failures", [])
        ],
    })
    manifest["generated_at"] = run_time
    validate(manifest)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {
        "published_count": len(published),
        "unmatched_count": len(unmatched),
        "published_scene_ids": published,
        "unmatched_scene_ids": unmatched,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--asset-dir", required=True, type=Path)
    args = parser.parse_args()
    result = publish(args.manifest, args.report, args.source_dir, args.asset_dir)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
