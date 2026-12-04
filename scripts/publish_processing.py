"""Publish processed Landsat previews and COGs into the public website manifest."""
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

VERSION = "landsat-environmental/0.2"


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")


def publish(manifest_path: Path, report_path: Path, source_dir: Path, asset_dir: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    generated_at = report.get("generated_at")
    if not generated_at:
        raise ValueError("Processing report has no generated_at timestamp")
    observations = manifest.get("observations", [])
    by_scene = {(obs.get("source_id"), obs.get("scene_id")): obs for obs in observations}

    asset_dir.mkdir(parents=True, exist_ok=True)
    published, unmatched, product_errors = [], [], []
    for result in report.get("results", []):
        scene_id = result.get("scene_id")
        obs = by_scene.get(("landsat-c2-l2", scene_id))
        if obs is None:
            unmatched.append(scene_id)
            continue

        stem = safe_name(scene_id)
        new_assets = []
        products = result.get("products", {})
        for key, product in products.items():
            cog_name = product.get("cog")
            preview_name = product.get("preview")
            if not cog_name or not preview_name:
                raise ValueError(f"Missing COG/preview name for {scene_id}/{key}")
            source_cog = source_dir / cog_name
            source_preview = source_dir / preview_name
            if not source_cog.is_file() or not source_preview.is_file():
                raise FileNotFoundError(f"Raster or preview missing for {scene_id}/{key}")

            final_cog = f"{stem}_{safe_name(key)}_cog.tif"
            final_preview = f"{stem}_{safe_name(key)}_preview.png"
            shutil.copy2(source_cog, asset_dir / final_cog)
            shutil.copy2(source_preview, asset_dir / final_preview)
            label = product.get("label", key.upper())
            new_assets.extend([
                {
                    "id": f"{scene_id}-{key}-preview",
                    "role": "preview",
                    "href": f"assets/landsat-processing/{final_preview}",
                    "media_type": "image/png",
                    "title": f"{label} preview · {result.get('acquired_at', '')[:10]}",
                },
                {
                    "id": f"{scene_id}-{key}-cog",
                    "role": "cog",
                    "href": f"assets/landsat-processing/{final_cog}",
                    "media_type": "image/tiff; application=geotiff; profile=cloud-optimized",
                    "title": f"Cloud Optimized GeoTIFF · {label}",
                },
            ])

        if not new_assets:
            unmatched.append(scene_id)
            continue

        obs["processed_at"] = generated_at
        obs["processing_version"] = VERSION
        obs["valid_pixel_pct"] = result.get("valid_pixel_pct")
        obs["optical_valid_pixel_pct"] = result.get("valid_pixel_pct")
        lst = products.get("lst")
        obs["thermal_valid_pixel_pct"] = lst.get("valid_pixel_pct") if lst else None
        obs["surface_temperature_c"] = lst.get("statistics") if lst else None
        obs["quality_flags"] = [
            flag for flag in obs.get("quality_flags", [])
            if flag.get("code") not in {
                "DISCOVERY_ONLY", "QA_PIXEL_SCREENED", "ST_QA_SCREENED",
                "LAND_SURFACE_TEMP_NOT_FIRE_TEMP", "EXPLORATORY_INDICES_NOT_VALIDATED",
                "MNDWI_IS_WATER_INDEX",
            }
        ]
        obs["quality_flags"].extend([
            {
                "code": "QA_PIXEL_SCREENED",
                "severity": "info",
                "message": "Landsat Collection 2 QA_PIXEL bits 0-5 were excluded from optical-index calculations.",
            },
            {
                "code": "EXPLORATORY_INDICES_NOT_VALIDATED",
                "severity": "warning",
                "message": "NDVI, NDMI and MNDWI are exploratory spectral indices, not crater-boundary or validated change measurements.",
            },
            {
                "code": "MNDWI_IS_WATER_INDEX",
                "severity": "info",
                "message": "MNDWI is a water index and is not interpreted as a crater segmentation result.",
            },
        ])
        if lst:
            obs["quality_flags"].extend([
                {
                    "code": "ST_QA_SCREENED",
                    "severity": "info",
                    "message": "Landsat surface-temperature pixels were filtered using ST_QA uncertainty at or below 5 K and QA_PIXEL cloud/shadow flags.",
                },
                {
                    "code": "LAND_SURFACE_TEMP_NOT_FIRE_TEMP",
                    "severity": "warning",
                    "message": "Landsat ST_B10 (Landsat 8/9) or ST_B6 (Landsat 4-7) estimates land-surface temperature at 30 m grid spacing; it is not flame temperature or crater-core temperature.",
                },
            ])

        assets = [
            asset for asset in obs.get("assets", [])
            if asset.get("role") not in {"preview", "cog"}
        ]
        obs["assets"] = assets + new_assets
        provenance = obs.setdefault("provenance", {})
        provenance["processing_version"] = VERSION
        provenance["published_at"] = generated_at
        published.append(scene_id)
        for issue in result.get("product_failures", []):
            product_errors.append({
                "stage": "raster_processing",
                "message": f"{issue.get('product')}: {issue.get('error')}",
                "scene_id": scene_id,
            })

    if not published:
        raise RuntimeError(
            "No processed scenes matched the current public manifest; refusing to publish an empty update."
        )

    pair_report_path = report_path.parent / "change" / "before-after-report.json"
    published_pairs = []
    if pair_report_path.is_file():
        pair_report = json.loads(pair_report_path.read_text(encoding="utf-8"))
        change_dir = asset_dir / "change"
        change_dir.mkdir(parents=True, exist_ok=True)
        manifest.setdefault("before_after_pairs", [])
        manifest.setdefault("change_products", [])
        for pair in pair_report.get("pairs", []):
            pair_id = safe_name(pair["id"])
            pair_assets = {}
            for role, filename in pair.get("files", {}).items():
                source = report_path.parent / "change" / filename
                if not source.is_file():
                    raise FileNotFoundError(f"Missing before/after COG: {source}")
                final = f"{pair_id}_{role}.tif"
                shutil.copy2(source, change_dir / final)
                pair_assets[role] = f"assets/landsat-processing/change/{final}"
            preview_source = report_path.parent / "change" / pair["preview"]
            if not preview_source.is_file():
                raise FileNotFoundError(f"Missing comparison preview: {preview_source}")
            preview_final = f"{pair_id}_comparison.png"
            shutil.copy2(preview_source, change_dir / preview_final)
            layer_preview_assets = {}
            for role, filename in pair.get("layer_previews", {}).items():
                layer_source = report_path.parent / "change" / filename
                if not layer_source.is_file():
                    raise FileNotFoundError(f"Missing {role} layer preview: {layer_source}")
                layer_final = f"{pair_id}_{role}.png"
                shutil.copy2(layer_source, change_dir / layer_final)
                layer_preview_assets[f"{role}_preview"] = f"assets/landsat-processing/change/{layer_final}"
            pair_record = {
                **pair,
                "assets": {
                    **pair_assets,
                    "preview": f"assets/landsat-processing/change/{preview_final}",
                    **layer_preview_assets,
                },
                "pipeline_repository": "https://github.com/Emir731/Darvaza-Pipeline",
                "processing_version": "landsat-co-registered-change/0.1",
                "published_at": generated_at,
            }
            manifest["before_after_pairs"] = [
                row for row in manifest["before_after_pairs"]
                if row.get("id") != pair_record["id"]
            ] + [pair_record]
            manifest["change_products"] = [
                row for row in manifest["change_products"]
                if row.get("id") != pair_record["id"]
            ] + [pair_record]
            published_pairs.append(pair_record["id"])

    finished_at = datetime.now(timezone.utc).isoformat()
    errors = product_errors + [
        {
            "stage": "raster_processing",
            "message": f"Unmatched in central manifest: {scene_id}",
            "scene_id": scene_id,
        }
        for scene_id in unmatched
    ]
    errors += [
        {
            "stage": "raster_processing",
            "message": str(failure.get("error", "Processing failed")),
            "scene_id": failure.get("scene_id"),
        }
        for failure in report.get("failures", [])
    ]
    manifest.setdefault("pipeline_runs", []).append({
        "id": f"landsat-environmental-{finished_at.replace(':', '').replace('-', '')}",
        "source_id": "landsat-c2-l2",
        "started_at": generated_at,
        "finished_at": finished_at,
        "status": "partial" if errors else "success",
        "stage_reached": "raster_processing",
        "scenes_discovered": int(report.get("selected_count", len(report.get("results", [])))),
        "scenes_published": len(published),
        "processing_version": VERSION,
        "errors": errors,
    })
    manifest["generated_at"] = finished_at
    validate(manifest)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {
        "published_count": len(published),
        "unmatched_count": len(unmatched),
        "published_scene_ids": published,
        "unmatched_scene_ids": unmatched,
        "product_failures": product_errors,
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
