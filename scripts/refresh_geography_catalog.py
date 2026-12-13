#!/usr/bin/env python3
"""Refresh the generation timestamp of the validated public geography catalogue."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def refresh(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0.0" or not isinstance(data.get("modules"), list):
        raise ValueError("Refusing to refresh an invalid geography catalogue")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    data["generated_at"] = stamp
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return stamp


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("geography/catalog.json")
    print(f"Refreshed catalogue timestamp: {refresh(target)}")
