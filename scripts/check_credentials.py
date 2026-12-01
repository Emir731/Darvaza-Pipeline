"""Validate optional provider credentials without exposing secret values."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import requests

TIMEOUT = 30
TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
    "protocol/openid-connect/token"
)


def main() -> int:
    failures = 0
    cdse_id = os.getenv("CDSE_CLIENT_ID", "").strip()
    cdse_secret = os.getenv("CDSE_CLIENT_SECRET", "").strip()
    earthdata = os.getenv("EARTHDATA_TOKEN", "").strip()
    firms = os.getenv("FIRMS_MAP_KEY", "").strip()
    hf_token = os.getenv("HF_TOKEN", "").strip()

    if cdse_id and cdse_secret:
        try:
            response = requests.post(
                TOKEN_URL,
                data={"grant_type": "client_credentials", "client_id": cdse_id,
                      "client_secret": cdse_secret},
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            if not response.json().get("access_token"):
                raise RuntimeError("No access token in response")
            print("OK: Copernicus Data Space credentials accepted.")
        except Exception as exc:
            failures += 1
            print(f"FAIL: Copernicus check ({type(exc).__name__}).")
    else:
        print("SKIP: Copernicus credentials incomplete; Sentinel download stage is not enabled yet.")

    if earthdata:
        try:
            response = requests.get(
                "https://ladsweb.modaps.eosdis.nasa.gov/archive/README",
                headers={"Authorization": f"Bearer {earthdata}"},
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            print("OK: NASA Earthdata token accepted for LAADS test resource.")
        except Exception as exc:
            failures += 1
            print(f"FAIL: NASA Earthdata check ({type(exc).__name__}).")
    else:
        print("SKIP: EARTHDATA_TOKEN not configured; NASA archive download stage is not enabled yet.")

    if firms:
        try:
            config = json.loads((Path(__file__).resolve().parents[1] / "config" / "darvaza-aoi.json").read_text())
            bbox = ",".join(str(x) for x in config["bbox_wgs84"])
            url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{firms}/VIIRS_SNPP_NRT/{bbox}/1"
            response = requests.get(url, timeout=TIMEOUT)
            response.raise_for_status()
            reader = csv.DictReader(io.StringIO(response.text))
            if not reader.fieldnames or "acq_date" not in reader.fieldnames or "latitude" not in reader.fieldnames:
                raise RuntimeError("FIRMS returned an unexpected CSV schema")
            print("OK: NASA FIRMS MAP_KEY accepted for the Darvaza VIIRS area query.")
        except requests.HTTPError as exc:
            failures += 1
            status = exc.response.status_code if exc.response is not None else "unknown"
            print(f"FAIL: NASA FIRMS area-query check (HTTP {status}).")
        except Exception as exc:
            failures += 1
            print(f"FAIL: NASA FIRMS area-query check ({type(exc).__name__}).")
    else:
        print("SKIP: FIRMS_MAP_KEY not configured; hotspot observations are optional.")

    if hf_token:
        try:
            response = requests.get(
                "https://huggingface.co/api/whoami-v2",
                headers={"Authorization": f"Bearer {hf_token}"},
                timeout=TIMEOUT,
            )
            response.raise_for_status()
            identity = response.json()
            if not identity.get("name"):
                raise RuntimeError("Hugging Face identity response was incomplete")
            print("OK: Hugging Face token accepted; account identity verified without exposing the token.")
        except Exception as exc:
            failures += 1
            status = exc.response.status_code if isinstance(exc, requests.HTTPError) and exc.response is not None else "unavailable"
            print(f"FAIL: Hugging Face token check (HTTP {status}; {type(exc).__name__}).")
    else:
        print("SKIP: HF_TOKEN not configured; Hugging Face dataset publishing is not enabled.")

    if failures:
        print(f"Credential checks completed with {failures} failure(s).")
        return 1
    print("Credential validation completed. No secrets were printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
