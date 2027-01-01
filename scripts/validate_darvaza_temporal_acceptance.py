#!/usr/bin/env python3
"""Hard acceptance gate for the five required Darvaza year-comparison modules."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import requests
from urllib.parse import quote


def year(value):
    text = str(value or "")
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else None


def asset_exists(href: str, root: Path) -> bool:
    value = str(href)
    if value.startswith(("https://", "http://")):
        url = value
    elif (root / value).is_file():
        return True
    else:
        url = "https://huggingface.co/datasets/drake31/darvaza-watch-data/resolve/main/" + quote(value, safe="/")
    try:
        response = requests.head(url, allow_redirects=True, timeout=30)
        return response.status_code == 200
    except requests.RequestException:
        return False


def published_pair(row, root: Path) -> bool:
    before, after = year(row.get("before_date")), year(row.get("after_date"))
    assets = row.get("assets") or {}
    delta = assets.get("delta") or (row.get("files") or {}).get("delta") or assets.get("matched_segments")
    preview = assets.get("delta_preview") or row.get("preview")
    bounds = row.get("preview_bounds_wgs84")
    if not before or not after or before == after:
        return False
    if not delta or not preview or not isinstance(bounds, list) or len(bounds) != 4:
        return False
    if not all(isinstance(value, (int, float)) for value in bounds):
        return False
    return asset_exists(delta, root) and asset_exists(preview, root)


def validate(manifest: dict, root: Path) -> dict:
    products = manifest.get("change_products") or manifest.get("before_after_pairs") or []
    checks = {
        "surface-reflectance": lambda p: (
            str(p.get("product", "")).lower().startswith("reflectance_")
            or str(p.get("product", "")).lower() in {"reflectance", "albedo"}
        ),
        "radar-backscatter": lambda p: (
            p.get("source_id") == "sentinel-1-rtc"
            and p.get("product") in {"vv", "vh", "backscatter"}
        ),
        "land-cover": lambda p: p.get("product") == "landcover",
        "terrain-elevation": lambda p: (
            p.get("product") == "elevation"
            and p.get("source_id") == "icesat-2-atl08"
            and p.get("change_method") == "same_RGT_same_beam_nearest_spatial_segment_difference"
        ),
        "crater-candidate-edge": lambda p: (
            p.get("product") == "crater_morphology"
            and p.get("change_method") == "experimental_candidate_consensus_difference"
            and p.get("scientific_status") == "exploratory_candidates_not_verified"
        ),
    }
    results = {}
    failures = []
    for module, predicate in checks.items():
        rows = [p for p in products if predicate(p) and published_pair(p, root)]
        results[module] = {
            "published_year_pair_count": len(rows),
            "year_pairs": sorted({
                f"{year(p.get('before_date'))}→{year(p.get('after_date'))}" for p in rows
            }),
        }
        if not rows:
            failures.append(module)
    report = {"status": "passed" if not failures else "failed", "modules": results, "missing_modules": failures}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if failures:
        raise RuntimeError("Required Darvaza year-comparison products are missing or their published assets are not present: " + ", ".join(failures))
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--dataset-root", type=Path, default=Path("central-data"))
    args = parser.parse_args()
    validate(json.loads(args.manifest.read_text(encoding="utf-8")), args.dataset_root)


if __name__ == "__main__":
    main()
