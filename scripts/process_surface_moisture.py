#!/usr/bin/env python3
"""Retrieve ERA5-Land soil-moisture reanalysis for the Darvaza region.

This is regional context at ERA5-Land grid scale, not a crater-scale or
satellite measurement. No values are interpolated or presented as observations.
"""
from __future__ import annotations

import csv
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

OUT = Path(os.getenv("MOISTURE_OUTPUT", "build/module-backups/darvaza/surface-moisture"))
LAT = float(os.getenv("MOISTURE_LAT", "40.25265"))
LON = float(os.getenv("MOISTURE_LON", "58.43970"))
VARIABLES = (
    "soil_moisture_0_to_7cm",
    "soil_moisture_7_to_28cm",
    "soil_moisture_28_to_100cm",
    "soil_moisture_100_to_255cm",
)
BASE_URL = "https://archive-api.open-meteo.com/v1/archive"
TIMEOUT = (20, 180)


def validate_payload(payload: dict) -> dict:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    if len(times) < 100:
        raise RuntimeError(f"ERA5-Land returned too few hourly timestamps: {len(times)}")
    parsed = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in times]
    if parsed != sorted(parsed) or len(parsed) != len(set(parsed)):
        raise RuntimeError("Hourly timestamps are not unique and monotonically increasing")
    result = {}
    for variable in VARIABLES:
        values = hourly.get(variable)
        if not isinstance(values, list) or len(values) != len(times):
            raise RuntimeError(f"Missing or misaligned soil-moisture variable: {variable}")
        valid = [float(x) for x in values if x is not None]
        if len(valid) < 100:
            raise RuntimeError(f"Insufficient valid values for {variable}: {len(valid)}")
        if any(not 0.0 <= x <= 1.0 for x in valid):
            raise RuntimeError(f"Out-of-range volumetric soil moisture in {variable}")
        ordered = sorted(valid)
        result[variable] = {
            "valid_hour_count": len(valid),
            "missing_hour_count": len(values) - len(valid),
            "min_m3_m3": round(min(valid), 5),
            "mean_m3_m3": round(sum(valid) / len(valid), 5),
            "median_m3_m3": round(ordered[len(ordered) // 2], 5),
            "max_m3_m3": round(max(valid), 5),
        }
    return {
        "start": parsed[0].isoformat(),
        "end": parsed[-1].isoformat(),
        "hour_count": len(times),
        "variables": result,
    }


def main() -> None:
    days_back = max(100, min(int(os.getenv("DAYS_BACK", "20000")), 20000))
    end = date.today() - timedelta(days=5)  # ERA5-Land archive latency allowance
    start = max(date(1950, 1, 1), end - timedelta(days=days_back))
    params = {
        "latitude": LAT,
        "longitude": LON,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": ",".join(VARIABLES),
        "models": "era5_land",
        "timezone": "UTC",
    }
    response = requests.get(BASE_URL, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    checked = validate_payload(payload)
    OUT.mkdir(parents=True, exist_ok=True)
    data_path = OUT / "era5-land-soil-moisture-hourly.json"
    data_path.write_text(json.dumps({
        "source": "Open-Meteo Historical Weather API",
        "underlying_dataset": "ECMWF ERA5-Land",
        "model": payload.get("generationtime_ms"),
        "latitude": payload.get("latitude"),
        "longitude": payload.get("longitude"),
        "elevation_m": payload.get("elevation"),
        "timezone": payload.get("timezone"),
        "hourly": payload["hourly"],
    }, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    csv_path = OUT / "era5-land-soil-moisture-hourly.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", *VARIABLES])
        for i, stamp in enumerate(payload["hourly"]["time"]):
            writer.writerow([stamp, *(payload["hourly"][v][i] for v in VARIABLES)])
    report = {
        "schema_version": "1.0.0",
        "module_id": "darvaza-surface-moisture",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "processed_review_pending",
        "source": {
            "provider": "ECMWF",
            "dataset": "ERA5-Land hourly reanalysis",
            "delivery": "Open-Meteo Historical Weather API",
            "url": BASE_URL,
            "model": "era5_land",
            "native_grid_approx_km": 9,
            "measurement": "volumetric soil water content (m3/m3)",
            "depth_layers": list(VARIABLES),
        },
        "location": {
            "requested_latitude": LAT,
            "requested_longitude": LON,
            "returned_latitude": payload.get("latitude"),
            "returned_longitude": payload.get("longitude"),
            "returned_elevation_m": payload.get("elevation"),
        },
        "coverage": checked,
        "outputs": [data_path.name, csv_path.name],
        "limitations": [
            "ERA5-Land is a land-surface reanalysis, not a direct satellite soil-moisture retrieval or in-situ station measurement.",
            "The approximately 9 km grid cannot resolve the Darvaza crater or its immediate rim; this is surrounding regional context only.",
            "Grid-cell values are not downscaled or interpolated to crater scale.",
            "The requested coordinate is snapped to the provider grid; returned coordinates are recorded separately.",
            "Soil moisture is volumetric water content by depth layer, not groundwater level or surface-water extent.",
        ],
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "coverage": checked, "outputs": report["outputs"]}, ensure_ascii=False))
    if checked["hour_count"] < 100:
        raise RuntimeError("Surface-moisture temporal coverage failed QA")


if __name__ == "__main__":
    main()
