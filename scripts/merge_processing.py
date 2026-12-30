"""Merge fresh discovery into the historical catalogue and preserve published raster products.

The merged manifest is written in place to the --current path; the workflow must then
copy that merged file into its canonical dataset staging directory before publishing.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_manifest import validate

PROCESSING_PREFIXES = ("landsat-environmental/", "landsat-mndwi/", "darvaza-s1-rtc/")


def is_processed(observation: dict) -> bool:
    return bool(
        observation.get("processed_at")
        and str(observation.get("processing_version", "")).startswith(PROCESSING_PREFIXES)
    )


def merge(previous: dict, current: dict) -> dict:
    current_observations = current.setdefault("observations", [])
    current_by_key = {
        (item.get("source_id"), item.get("scene_id")): item
        for item in current_observations
    }
    preserved = 0
    appended = 0

    for old in previous.get("observations", []):
        key = (old.get("source_id"), old.get("scene_id"))
        new = current_by_key.get(key)
        if new is None:
            # Keep the full historical catalogue, including unprocessed GRD/S2
            # records and FIRMS CSV observations, across incremental refreshes.
            current_observations.append(old)
            current_by_key[key] = old
            appended += 1
            continue

        # Keep the fresh catalogue thumbnail when present, but retain older
        # metadata/CSV/preview assets that the incremental response omitted.
        assets_by_id = {
            asset.get("id"): asset
            for asset in new.get("assets", [])
            if asset.get("id")
        }
        for asset in old.get("assets", []):
            if asset.get("id") and asset.get("id") not in assets_by_id:
                assets_by_id[asset["id"]] = asset
        new["assets"] = list(assets_by_id.values())

        if not is_processed(old):
            continue

        for field in (
            "processed_at", "processing_version", "valid_pixel_pct",
            "optical_valid_pixel_pct", "thermal_valid_pixel_pct", "surface_temperature_c",
        ):
            if field in old:
                new[field] = old[field]

        flags_by_code = {
            flag.get("code"): flag
            for flag in new.get("quality_flags", [])
            if flag.get("code") and flag.get("code") != "DISCOVERY_ONLY"
        }
        for flag in old.get("quality_flags", []):
            if flag.get("code") and flag.get("code") != "DISCOVERY_ONLY":
                flags_by_code[flag["code"]] = flag
        new["quality_flags"] = list(flags_by_code.values())

        old_provenance = old.get("provenance", {})
        provenance = new.setdefault("provenance", {})
        for field in ("processing_version", "published_at"):
            if old_provenance.get(field):
                provenance[field] = old_provenance[field]
        preserved += 1

    current_runs = current.setdefault("pipeline_runs", [])
    current_run_ids = {run.get("id") for run in current_runs}
    for run in previous.get("pipeline_runs", []):
        if run.get("id") not in current_run_ids:
            current_runs.append(run)
            current_run_ids.add(run.get("id"))
    current_runs.sort(key=lambda run: str(run.get("finished_at") or run.get("started_at") or ""))
    if len(current_runs) > 1000:
        current_runs = current_runs[-1000:]
    current["pipeline_runs"] = current_runs

    # Source metadata must be merged alongside observations. A fresh discovery
    # can return an older lookback-window timestamp than the last-known-good archive.
    previous_sources = {
        source.get("id"): source for source in previous.get("sources", [])
        if source.get("id")
    }
    by_source = {}
    for observation in current_observations:
        by_source.setdefault(observation.get("source_id"), []).append(observation)
    for source in current.get("sources", []):
        source_id = source.get("id")
        rows = by_source.get(source_id, [])
        old_source = previous_sources.get(source_id, {})
        if rows:
            source["scene_count"] = len(rows)
        elif old_source.get("scene_count"):
            source["scene_count"] = max(
                int(source.get("scene_count") or 0),
                int(old_source.get("scene_count") or 0),
            )
        acquisitions = [
            value for value in [
                source.get("last_successful_acquisition"),
                old_source.get("last_successful_acquisition"),
                *(row.get("acquired_at") for row in rows if row.get("acquired_at")),
            ] if value
        ]
        if acquisitions:
            source["last_successful_acquisition"] = max(acquisitions)

        # A transient discovery failure must not erase evidence of prior
        # successfully processed products. Keep the source visibly degraded,
        # not failing, while the last-known-good archive remains available.
        if source.get("status") == "failing" and (
            any(is_processed(row) for row in rows)
            or (old_source.get("scene_count", 0) and old_source.get("status") in ("healthy", "degraded"))
        ):
            source["status"] = "degraded"

    current_observations.sort(key=lambda row: str(row.get("acquired_at") or ""), reverse=True)

    for field in ("before_after_pairs", "change_products"):
        if not current.get(field) and previous.get(field):
            current[field] = previous[field]

    old_series = previous.get("time_series") or {}
    new_series = current.setdefault("time_series", {})
    for key, value in old_series.items():
        if new_series.get(key) is None and value is not None:
            new_series[key] = value
        elif key == "crater_segmentation" and isinstance(value, dict) and isinstance(new_series.get(key), dict):
            # Preserve accumulated candidate scenes and suitability rejections when discovery
            # emits an empty segmentation placeholder or a partial series object.
            merged_series = {**value, **new_series[key]}
            for list_key in ("candidate_scenes", "quality_rejections"):
                by_scene = {str(row.get("scene_id")): row for row in value.get(list_key, []) if row.get("scene_id")}
                for row in new_series[key].get(list_key, []):
                    if row.get("scene_id"):
                        by_scene[str(row["scene_id"])] = row
                merged_series[list_key] = sorted(by_scene.values(), key=lambda row: str(row.get("acquired_at") or ""))
            merged_series["scenes_processed"] = len(merged_series.get("candidate_scenes", []))
            merged_series["quality_rejected_count"] = len(merged_series.get("quality_rejections", []))
            new_series[key] = merged_series

    validate(current)
    return {
        "manifest": current,
        "preserved_observations": preserved,
        "appended_historical_observations": appended,
        "preserved_processing_runs": sum(
            str(run.get("processing_version", "")).startswith(PROCESSING_PREFIXES)
            for run in current_runs
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    args = parser.parse_args()
    previous = json.loads(args.previous.read_text(encoding="utf-8"))
    current = json.loads(args.current.read_text(encoding="utf-8"))
    result = merge(previous, current)
    merged_manifest = result["manifest"]
    previous_processed = sum(is_processed(row) for row in previous.get("observations", []))
    merged_processed = sum(is_processed(row) for row in merged_manifest.get("observations", []))
    if merged_processed < previous_processed:
        raise RuntimeError(
            f"Historical processed-scene preservation failed: {merged_processed} < {previous_processed}"
        )
    result["processed_observations_after_merge"] = merged_processed
    result["previous_processed_observations"] = previous_processed
    args.current.write_text(
        json.dumps(result["manifest"], indent=2) + "\n", encoding="utf-8"
    )
    del result["manifest"]
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
