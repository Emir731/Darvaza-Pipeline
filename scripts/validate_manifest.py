"""Validate the generated public manifest against the Darvaza Watch v1 contract."""
from __future__ import annotations
import json
import sys
from datetime import datetime
from pathlib import Path

REQUIRED_TOP = {"schema_version", "generated_at", "is_sample", "aoi", "sources", "observations", "before_after_pairs", "change_products", "pipeline_runs", "time_series"}
REQUIRED_SOURCE = {"id", "name", "provider", "instrument", "product_family", "sensing", "has_thermal_band", "auth_method", "repository_url", "status", "last_checked", "last_successful_acquisition", "scene_count"}
REQUIRED_OBSERVATION = {"id", "source_id", "scene_id", "acquired_at", "processed_at", "processing_version", "cloud_cover_pct", "valid_pixel_pct", "crs", "resolution_m", "quality_flags", "assets", "provenance"}
REQUIRED_PROVENANCE = {"pipeline_repository", "commit_sha", "run_id", "processing_version", "input_scene_ids", "software", "published_at"}
VALID_STATUSES = {"not_connected", "not_configured", "pending", "healthy", "no_detections", "degraded", "failing"}
VALID_SENSING = {"optical", "sar", "thermal", "optical_thermal"}
VALID_ASSET_ROLES = {"thumbnail", "preview", "cog", "mask", "change", "metadata"}

def require_iso(value, label, nullable=False):
    if value is None and nullable:
        return
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an ISO-8601 string")
    datetime.fromisoformat(value.replace("Z", "+00:00"))

def validate(data):
    if not isinstance(data, dict):
        raise ValueError("Manifest root must be an object")
    missing = REQUIRED_TOP - data.keys()
    if missing:
        raise ValueError(f"Missing top-level keys: {sorted(missing)}")
    if not isinstance(data["schema_version"], str) or not data["schema_version"].startswith("1."):
        raise ValueError("Unsupported manifest schema version")
    require_iso(data["generated_at"], "generated_at", nullable=True)
    aoi = data["aoi"]
    if not isinstance(aoi, dict) or not {"id", "name", "region", "country", "center", "bbox", "crs"} <= aoi.keys():
        raise ValueError("Invalid AOI object")
    if len(aoi["bbox"]) != 4 or aoi["bbox"][0] >= aoi["bbox"][2] or aoi["bbox"][1] >= aoi["bbox"][3]:
        raise ValueError("Invalid AOI bbox")
    source_ids = set()
    for source in data["sources"]:
        if REQUIRED_SOURCE - source.keys():
            raise ValueError(f"Invalid source object: {source.get('id')}")
        if source["id"] in source_ids:
            raise ValueError(f"Duplicate source id: {source['id']}")
        source_ids.add(source["id"])
        if source["status"] not in VALID_STATUSES or source["sensing"] not in VALID_SENSING:
            raise ValueError(f"Invalid source status or sensing: {source['id']}")
        if source["scene_count"] is not None and source["scene_count"] < 0:
            raise ValueError(f"Invalid scene count: {source['id']}")
    observation_ids = set()
    for obs in data["observations"]:
        if REQUIRED_OBSERVATION - obs.keys():
            raise ValueError(f"Invalid observation object: {obs.get('id')}")
        if obs["id"] in observation_ids:
            raise ValueError(f"Duplicate observation id: {obs['id']}")
        observation_ids.add(obs["id"])
        if obs["source_id"] not in source_ids:
            raise ValueError(f"Unknown source id in observation: {obs['id']}")
        require_iso(obs["acquired_at"], f"{obs['id']}.acquired_at")
        require_iso(obs["processed_at"], f"{obs['id']}.processed_at", nullable=True)
        if not isinstance(obs["resolution_m"], (int, float)) or obs["resolution_m"] <= 0:
            raise ValueError(f"Invalid resolution: {obs['id']}")
        if REQUIRED_PROVENANCE - obs["provenance"].keys():
            raise ValueError(f"Invalid provenance: {obs['id']}")
        for asset in obs["assets"]:
            if not asset.get("href") or asset.get("role") not in VALID_ASSET_ROLES:
                raise ValueError(f"Invalid asset in {obs['id']}")
    for run in data["pipeline_runs"]:
        if run.get("source_id") not in source_ids:
            raise ValueError(f"Unknown source id in pipeline run: {run.get('id')}")
        if run.get("status") not in {"success", "partial", "failed", "running", "skipped", "empty"}:
            raise ValueError(f"Invalid pipeline run status: {run.get('id')}")
    return True

def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "build/manifest.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    validate(data)
    print(f"Manifest valid: {len(data['sources'])} sources, {len(data['observations'])} observations, {len(data['change_products'])} change products.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
