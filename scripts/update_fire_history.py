"""Persist daily FIRMS checks so zero detections remain visible over time."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else default
    except (OSError, json.JSONDecodeError):
        return default


def update_history(manifest_path: Path, previous_path: Path, output_path: Path) -> dict:
    manifest = load_json(manifest_path, {})
    summary = manifest.get("fire_detection_summary") or {}
    history = load_json(previous_path, {"schema_version": "1.0", "feeds": {}})
    feeds = history.setdefault("feeds", {})
    checked_at = summary.get("checked_at")
    for feed_id, result in (summary.get("feeds") or {}).items():
        if result.get("status") != "checked":
            continue
        records = {item["date"]: item for item in feeds.get(feed_id, []) if item.get("date")}
        for daily in result.get("daily", []):
            date = daily.get("date")
            if not date:
                continue
            records[date] = {
                "date": date,
                "checked_at": checked_at,
                "detections": int(daily.get("detections", 0)),
                "status": "checked",
            }
        feeds[feed_id] = sorted(records.values(), key=lambda item: item["date"])[-365:]
    history["schema_version"] = "1.0"
    history["updated_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")
    return history


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = update_history(args.manifest, args.previous, args.output)
    print("FIRMS history updated: " + ", ".join(f"{key}={len(value)} daily records" for key, value in result["feeds"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
