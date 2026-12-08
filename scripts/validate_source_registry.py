#!/usr/bin/env python3
"""Validate Darvaza Watch's multi-source provenance and fallback policy."""
from __future__ import annotations
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

EXPECTED = {
    "topography", "desertification", "rivers", "water", "land-cover", "geology",
    "elevation-3d", "caspian-coast", "climate", "change-detection", "temperature", "darvaza",
}

def validate(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0.0":
        raise ValueError("schema_version must be 1.0.0")
    policy = data.get("policy", {})
    for key in ("principle", "fallback", "disagreement", "missing_data"):
        if not policy.get(key):
            raise ValueError(f"policy.{key} is required")
    modules = data.get("modules")
    if not isinstance(modules, list):
        raise ValueError("modules must be an array")
    ids = [m.get("id") for m in modules]
    if len(ids) != len(set(ids)) or set(ids) != EXPECTED:
        raise ValueError("registry must contain exactly the 12 unique Darvaza geography modules")
    for module in modules:
        seen_sources = set()
        if not module.get("measurement_group") or not module.get("primary") or not isinstance(module.get("backups"), list) or not module["backups"]:
            raise ValueError(f"{module.get('id')} needs a measurement_group, primary, and at least one backup")
        records = [module["primary"], *module["backups"]]
        for index, source in enumerate(records):
            sid = source.get("id")
            if not sid or sid in seen_sources:
                raise ValueError(f"missing or duplicate source id: {sid}")
            seen_sources.add(sid)
            for key in ("name", "provider", "resolution", "url"):
                if not source.get(key):
                    raise ValueError(f"{sid} is missing {key}")
            if urlparse(source["url"]).scheme != "https":
                raise ValueError(f"{sid} source URL must use HTTPS")
            expected_role = "primary" if index == 0 else "backup"
            if source.get("role") != expected_role:
                raise ValueError(f"{sid} must have role={expected_role}")
            if source.get("measurement_group") != module["measurement_group"]:
                raise ValueError(f"{sid} is not compatible with measurement group {module['measurement_group']}")
            if source.get("automatic_substitution") is not False:
                raise ValueError(f"{sid} must prohibit silent automatic substitution")
        if len(module["backups"]) < 1:
            raise ValueError(f"{module['id']} must define at least one backup")
        if not module.get("quality_gate") or not module.get("scientific_limitations"):
            raise ValueError(f"{module['id']} needs quality_gate and scientific_limitations")
    status = data.get("automation_status", {})
    for key in ("registry", "validation", "scheduled_provider_health", "cross_sensor_raster_ingestion", "automatic_fusion", "note"):
        if key not in status:
            raise ValueError(f"automation_status.{key} must be explicit")
    if status["registry"] != "implemented_in_this_change" or status["validation"] != "implemented_in_this_change":
        raise ValueError("registry and validation must be marked implemented")
    return data

def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("geography/source-registry.json")
    data = validate(path)
    print(f"PASS: {len(data['modules'])} modules; {sum(1 + len(m['backups']) for m in data['modules'])} source records; no silent cross-variable substitution.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
