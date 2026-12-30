#!/usr/bin/env python3
"""Check reachability of registered source landing pages and service endpoints.

This is a provider-link health check only. HTTP reachability does not mean that
a raster product is available, current, licensed for redistribution, or ingested.
"""
from __future__ import annotations
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

USER_AGENT = "Darvaza-Watch-SourceHealth/1.0 (+https://github.com/Emir731/Darvaza-Pipeline)"
TIMEOUT = 18

def classify_status(code: int) -> str:
    if 200 <= code < 400:
        return "reachable"
    if code in (401, 403, 405):
        return "restricted"
    if code == 429:
        return "rate_limited"
    return "unavailable"

def request_status(url: str) -> tuple[int | None, str | None]:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    last_error = None
    for attempt in range(3):
        for method in ("HEAD", "GET"):
            try:
                request = Request(url, headers={**headers, "Range": "bytes=0-0"}, method=method)
                with urlopen(request, timeout=TIMEOUT) as response:
                    return int(response.status), None
            except HTTPError as error:
                if method == "HEAD":
                    last_error = f"HTTP {error.code}; trying GET"
                    continue
                if error.code in (429, 500, 502, 503, 504) and attempt < 2:
                    last_error = f"HTTP {error.code}; retrying"
                    time.sleep(1.5 * (attempt + 1))
                    break
                return int(error.code), str(error)
            except (URLError, TimeoutError, OSError) as error:
                last_error = str(error)
                break
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    return None, last_error or "request failed"

def collect_sources(registry: dict) -> list[dict]:
    records = []
    for module in registry.get("modules", []):
        for role, key in (("primary", "primary"), ("backup", "backups"), ("context_only", "context_sources")):
            values = [module[key]] if role == "primary" and module.get(key) else module.get(key, [])
            for source in values:
                records.append({
                    "module_id": module.get("id"),
                    "role": role,
                    "source_id": source.get("id"),
                    "name": source.get("name"),
                    "integration_status": source.get("integration_status"),
                    "url": source.get("url"),
                })
    # Deduplicate identical URLs while preserving all source references.
    by_url = {}
    for record in records:
        by_url.setdefault(record["url"], []).append(record)
    return [{"url": url, "sources": sources} for url, sources in by_url.items() if url]

def check_group(group: dict) -> dict:
    code, error = request_status(group["url"])
    health = classify_status(code) if code is not None else "unavailable"
    return {
        "url": group["url"],
        "health": health,
        "http_status": code,
        "error": error,
        "sources": group["sources"],
        "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }

def build_report(registry: dict, workers: int = 6) -> dict:
    groups = collect_sources(registry)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 10))) as pool:
        futures = [pool.submit(check_group, group) for group in groups]
        for future in as_completed(futures):
            results.append(future.result())
    results.sort(key=lambda row: row["url"])
    counts = {key: sum(row["health"] == key for row in results)
              for key in ("reachable", "restricted", "rate_limited", "unavailable")}
    overall = "degraded" if counts["unavailable"] else (
        "limited" if counts["restricted"] or counts["rate_limited"] else "healthy"
    )
    return {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "overall_status": overall,
        "check_type": "source_landing_page_or_service_endpoint_reachability_only",
        "not_evidence_of": [
            "product download availability",
            "latest acquisition coverage",
            "raster validity or scientific accuracy",
            "licence or redistribution permission",
            "successful ingestion into Darvaza Watch",
        ],
        "summary": {"unique_urls": len(results), **counts},
        "results": results,
    }

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", default="geography/source-registry.json")
    parser.add_argument("--output", default="build/source-provider-health.json")
    args = parser.parse_args()
    registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
    report = build_report(registry)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"overall_status": report["overall_status"], **report["summary"]}, ensure_ascii=False))
    for row in report["results"]:
        print(f"{row['health'].upper():12} HTTP {row['http_status'] or '—':>4} {row['url']}")
    return 1 if report["overall_status"] == "degraded" else 0

if __name__ == "__main__":
    raise SystemExit(main())
