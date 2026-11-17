"""Discover NISAR GCOV repeat-pass candidates over the Darvaza AOI.

This stage publishes catalogue metadata only. It deliberately does not label a
backscatter difference as crater-temperature, deformation, or environmental change.
"""
from __future__ import annotations
import json, os, re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

AOI = json.loads((Path(__file__).resolve().parents[1] / "config/darvaza-aoi.json").read_text())
VERSION = "nisar-catalogue/0.1"


def parse_scene_name(name: str) -> dict | None:
    """Parse the documented NISAR L2 GCOV scene-name fields conservatively."""
    match = re.search(r"NISAR_L2_PR_GCOV_[^_]+_(?P<track>[^_]+)_(?P<direction>[^_]+)_(?P<frame>[^_]+).*?(?P<date>20\\d{2})(?P<month>\\d{2})(?P<day>\\d{2})T", name)
    if not match:
        return None
    d = match.groupdict()
    try:
        acquired = date(int(d["date"]), int(d["month"]), int(d["day"])).isoformat()
    except ValueError:
        return None
    return {"track": d["track"], "direction": d["direction"], "frame": d["frame"], "date": acquired}


def pair_repeat_passes(products: list[dict]) -> list[dict]:
    """Pair adjacent acquisitions only when track, direction and frame match."""
    groups: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for item in products:
        name = str(item.get("sceneName") or item.get("fileID") or item.get("name") or "")
        parsed = parse_scene_name(name)
        if parsed:
            key = (parsed["track"], parsed["direction"], parsed["frame"])
            groups[key][parsed["date"]] = {"scene_id": name, **parsed}
    pairs = []
    for (track, direction, frame), scenes in groups.items():
        ordered = sorted(scenes)
        for before, after in zip(ordered, ordered[1:]):
            pairs.append({
                "id": f"nisar-{track}-{direction}-{frame}-{before}-{after}",
                "track": track, "direction": direction, "frame": frame,
                "before": scenes[before], "after": scenes[after],
                "status": "catalogue_pair_candidate",
                "processing_status": "not_processed",
            })
    return sorted(pairs, key=lambda p: p["after"]["date"], reverse=True)


def search_products(days: int = 730) -> list[dict]:
    """Query ASF DAAC for NISAR GCOV products intersecting the configured AOI."""
    try:
        import asf_search as asf
    except ImportError as exc:
        raise RuntimeError("Install asf_search to query the NISAR catalogue") from exc
    token = os.environ.get("EDL_TOKEN", "").strip()
    if not token:
        raise RuntimeError("EDL_TOKEN is not configured; authenticated NISAR search is unavailable")
    session = asf.ASFSession()
    session.auth_with_token(token)
    west, south, east, north = AOI["bbox_wgs84"]
    wkt = f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=max(30, min(days, 730)))
    results = asf.search(dataset="NISAR", processingLevel="GCOV",
                         intersectsWith=wkt, start=start.isoformat(),
                         end=end.isoformat(), maxResults=1000)
    rows = []
    for product in results:
        props = getattr(product, "properties", {}) or {}
        name = props.get("sceneName") or props.get("fileID")
        if name:
            rows.append({"sceneName": name, "startTime": props.get("startTime"),
                         "pathNumber": props.get("pathNumber"),
                         "flightDirection": props.get("flightDirection")})
    return rows


def main() -> int:
    output = Path(os.environ.get("NISAR_OUTPUT", "build/nisar"))
    output.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        products = search_products(int(os.getenv("NISAR_DAYS_BACK", "730")))
        pairs = pair_repeat_passes(products)
        payload = {
            "schema_version": "1.0.0", "generated_at": generated,
            "aoi": {"id": "darvaza-crater", "bbox_wgs84": AOI["bbox_wgs84"]},
            "source": "NASA/ASF DAAC NISAR GCOV catalogue",
            "processing_version": VERSION, "scenes_discovered": len(products),
            "pair_candidates": pairs, "processed_pairs": [],
            "status": "pair_candidates_found" if pairs else "no_repeat_pairs_found",
            "scientific_note": "Catalogue pairing only. No HDF5 pixels were downloaded or analysed; no environmental-change claim is made.",
            "error": None,
        }
        status = 0
    except Exception as exc:
        payload = {
            "schema_version": "1.0.0", "generated_at": generated,
            "aoi": {"id": "darvaza-crater", "bbox_wgs84": AOI["bbox_wgs84"]},
            "source": "NASA/ASF DAAC NISAR GCOV catalogue",
            "processing_version": VERSION, "scenes_discovered": 0,
            "pair_candidates": [], "processed_pairs": [],
            "status": "unavailable",
            "scientific_note": "No NISAR raster analysis is available from this run.",
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
        }
        print(payload["error"])
        status = 0 if "not configured" in str(exc) else 1
    (output / "nisar.json").write_text(json.dumps(payload, indent=2) + "\\n")
    print(f"NISAR catalogue: {payload['status']}; {len(payload['pair_candidates'])} pair candidates")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
