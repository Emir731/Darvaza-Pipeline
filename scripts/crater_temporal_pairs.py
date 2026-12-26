"""Helpers for matching Sentinel-2 crater candidates across acquisition years."""
from __future__ import annotations
import re

_TILE_PATTERN = re.compile(r"_T(\d{2}[A-Z]{3})_")

def sentinel2_tile(scene_id: str) -> str:
    """Return the Sentinel-2 MGRS tile token, or unknown when absent."""
    match = _TILE_PATTERN.search(str(scene_id or ""))
    return match.group(1) if match else "unknown"
