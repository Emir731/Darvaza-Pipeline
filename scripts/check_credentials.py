"""Validate optional provider credentials without exposing secret values."""
from __future__ import annotations

import os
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
            url = f"https://firms.modaps.eosdis.nasa.gov/api/country/csv/{firms}/world/1"
            response = requests.get(url, timeout=TIMEOUT)
            response.raise_for_status()
            if not response.text.strip():
                raise RuntimeError("Empty response")
            print("OK: NASA FIRMS MAP_KEY accepted.")
        except Exception as exc:
            failures += 1
            print(f"FAIL: FIRMS check ({type(exc).__name__}).")
    else:
        print("SKIP: FIRMS_MAP_KEY not configured; hotspot observations are optional.")

    if failures:
        print(f"Credential checks completed with {failures} failure(s).")
        return 1
    print("Credential validation completed. No secrets were printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
