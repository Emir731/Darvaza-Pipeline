#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, time, urllib.request
from pathlib import Path

DEFAULT_URL = "https://huggingface.co/datasets/drake31/darvaza-watch-data/resolve/main/manifest.json"
PAIR_KEYS = ("change_products", "before_after_pairs")

def merge_rows(remote, local):
    merged = {}
    for rows in (remote, local):
        for row in rows:
            if not isinstance(row, dict) or not str(row.get("id") or "").strip():
                raise ValueError("Every comparison record must have a non-empty id")
            merged[str(row["id"])] = row
    return sorted(merged.values(), key=lambda row: (
        str(row.get("before_acquired_at") or row.get("before_date") or ""),
        str(row.get("after_acquired_at") or row.get("after_date") or ""),
        str(row["id"])))

def merge_manifests(local, remote, require_pairs=False):
    if not isinstance(local.get("observations"), list) or not isinstance(remote.get("observations"), list):
        raise ValueError("Both manifests must contain observations arrays")
    if len(remote["observations"]) < 1000:
        raise ValueError(f"Truncated canonical manifest: {len(remote['observations'])} observations")
    for key in PAIR_KEYS:
        a, b = local.get(key) or [], remote.get(key) or []
        if not isinstance(a, list) or not isinstance(b, list):
            raise ValueError(f"{key} must be an array")
        local[key] = merge_rows(b, a)
    if require_pairs and (not local["change_products"] or not local["before_after_pairs"]):
        raise ValueError("Canonical before/after comparison products are missing")
    return local

def fetch_canonical(url, attempts=5):
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            separator = "&" if "?" in url else "?"
            fresh_url = url + separator + "download=true&darvaza_refresh=" + str(time.time_ns())
            request = urllib.request.Request(fresh_url, headers={
                "Cache-Control": "no-cache, no-store, max-age=0",
                "Pragma": "no-cache",
                "User-Agent": "Darvaza-Watch-canonical-manifest-merge/1.0"})
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list) or len(payload["observations"]) < 1000:
                raise ValueError("Canonical manifest is truncated or invalid")
            return payload
        except Exception as exc:
            last_error = exc
            print(f"Canonical fetch failed ({attempt}/{attempts}): {type(exc).__name__}: {exc}")
            if attempt < attempts:
                time.sleep(min(2 ** (attempt - 1), 8))
    raise RuntimeError("Fresh canonical manifest fetch failed; refusing a destructive publish") from last_error

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--require-pairs", action="store_true")
    args = parser.parse_args()
    local = json.loads(args.manifest.read_text(encoding="utf-8"))
    remote = fetch_canonical(args.url)
    before = {key: len(local.get(key) or []) for key in PAIR_KEYS}
    merged = merge_manifests(local, remote, require_pairs=args.require_pairs)
    args.manifest.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status":"comparison_metadata_preserved","before":before,
        "canonical":{key:len(remote.get(key) or []) for key in PAIR_KEYS},
        "after":{key:len(merged[key]) for key in PAIR_KEYS}}, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
