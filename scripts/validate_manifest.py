"""Validate the generated public manifest against the website's v1 contract."""
from __future__ import annotations
import json
import sys
from pathlib import Path

REQUIRED_TOP = {"schema_version", "generated_at", "is_sample", "aoi", "sources", "observations", "before_after_pairs", "change_products", "pipeline_runs", "time_series"}
REQUIRED_SOURCE = {"id", "name", "provider", "instrument", "product_family", "sensing", "has_thermal_band", "auth_method", "repository_url", "status", "last_checked", "last_successful_acquisition", "scene_count"}
REQUIRED_OBSERVATION = {"id", "source_id", "scene_id", "acquired_at", "processed_at", "processing_version", "cloud_cover_pct", "valid_pixel_pct", "crs", "resolution_m", "quality_flags", "assets", "provenance"}
REQUIRED_PROVENANCE = {"pipeline_repository", "commit_sha", "run_id", "processing_version", "input_scene_ids", "software", "published_at"}

def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "build/manifest.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    missing = REQUIRED_TOP - data.keys()
    if missing:
        raise SystemExit(f"Missing top-level keys: {sorted(missing)}")
    if not str(data["schema_version"]).startswith("1."):
        raise SystemExit("Unsupported manifest schema version")
    ids = set()
    for source in data["sources"]:
        if REQUIRED_SOURCE - source.keys():
            raise SystemExit(f"Invalid source object: {source.get('id')}")
        if source["status"] not in {"not_connected", "pending", "healthy", "degraded", "failing"}:
            raise SystemExit(f"Invalid source status: {source['status']}")
    for obs in data["observations"]:
        if REQUIRED_OBSERVATION - obs.keys():
            raise SystemExit(f"Invalid observation object: {obs.get('id')}")
        if obs["id"] in ids:
            raise SystemExit(f"Duplicate observation id: {obs['id']}")
        ids.add(obs["id"])
        if REQUIRED_PROVENANCE - obs["provenance"].keys():
            raise SystemExit(f"Invalid provenance: {obs['id']}")
        if obs["resolution_m"] <= 0:
            raise SystemExit(f"Invalid resolution: {obs['id']}")
        for asset in obs["assets"]:
            if not asset.get("href") or asset.get("role") not in {"thumbnail", "preview", "cog", "mask", "change", "metadata"}:
                raise SystemExit(f"Invalid asset in {obs['id']}")
    print(f"Manifest valid: {len(data['sources'])} sources, {len(data['observations'])} observations, {len(data['change_products'])} change products.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
