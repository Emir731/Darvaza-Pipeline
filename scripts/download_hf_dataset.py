#!/usr/bin/env python3
"""Download the current public Darvaza Watch dataset snapshot for an update run."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from huggingface_hub import snapshot_download

def download_metadata_snapshot(output_dir: Path, repo_id: str, token: str) -> None:
    """Download the canonical manifest and geography assets referenced by its catalogue."""
    snapshot_download(
        repo_id=repo_id,
        repo_type="dataset",
        local_dir=str(output_dir),
        token=token,
        allow_patterns=["manifest.json", "geography/assets/turkmenistan-waterways.geojson"],
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-id", default=os.getenv("HF_DATASET_REPO", "drake31/darvaza-watch-data"))
    args = parser.parse_args()
    token = os.getenv("HF_TOKEN")
    if not token:
        raise SystemExit("HF_TOKEN is required to download and publish the canonical dataset.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    download_metadata_snapshot(args.output_dir, args.repo_id, token)
    manifest = args.output_dir / "manifest.json"
    if not manifest.is_file():
        raise SystemExit("The Hugging Face dataset snapshot has no manifest.json.")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data.get("observations"), list) or not isinstance(data.get("sources"), list):
        raise SystemExit("The Hugging Face manifest is missing observations or sources arrays.")
    print(f"Downloaded canonical dataset {args.repo_id}: {len(data['observations'])} observations.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
