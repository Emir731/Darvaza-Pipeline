"""Check configured Darvaza data-provider credentials without printing secrets."""
from __future__ import annotations

import os
import sys
import requests

TIMEOUT = 30
TOKEN_URL = (
    "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
    "protocol/openid-connect/token"
)

def main() -> int:
    required = {
        "EARTHDATA_TOKEN": os.getenv("EARTHDATA_TOKEN", "").strip(),
        "CDSE_CLIENT_ID": os.getenv("CDSE_CLIENT_ID", "").strip(),
        "CDSE_CLIENT_SECRET": os.getenv("CDSE_CLIENT_SECRET", "").strip(),
        "FIRMS_MAP_KEY": os.getenv("FIRMS_MAP_KEY", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        print("Missing GitHub Actions secrets:")
        for name in missing:
            print(f" - {name}")
        print("Add them in Settings > Secrets and variables > Actions.")
        return 2

    failures = 0

    # Copernicus Data Space: obtain a short-lived access token using client credentials.
    try:
        response = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": required["CDSE_CLIENT_ID"],
                "client_secret": required["CDSE_CLIENT_SECRET"],
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not token:
            raise RuntimeError("Token response did not contain an access token.")
        print("OK: Copernicus OAuth credentials accepted.")
    except Exception as exc:
        failures += 1
        print(f"FAIL: Copernicus OAuth check ({type(exc).__name__}).")

    # NASA Earthdata: check access to a small LAADS archive text file.
    try:
        response = requests.get(
            "https://ladsweb.modaps.eosdis.nasa.gov/archive/README",
            headers={"Authorization": f"Bearer {required['EARTHDATA_TOKEN']}"},
            timeout=TIMEOUT,
            allow_redirects=True,
        )
        response.raise_for_status()
        if not response.text.strip():
            raise RuntimeError("The test response was empty.")
        print("OK: NASA Earthdata token can access the LAADS test resource.")
    except Exception as exc:
        failures += 1
        print(f"FAIL: NASA Earthdata check ({type(exc).__name__}).")

    # NASA FIRMS: request a small one-day global country summary.
    try:
        url = (
            "https://firms.modaps.eosdis.nasa.gov/api/country/csv/"
            f"{required['FIRMS_MAP_KEY']}/world/1"
        )
        response = requests.get(url, timeout=TIMEOUT)
        response.raise_for_status()
        if not response.text.strip():
            raise RuntimeError("The test response was empty.")
        print("OK: NASA FIRMS MAP_KEY accepted.")
    except Exception as exc:
        failures += 1
        print(f"FAIL: NASA FIRMS check ({type(exc).__name__}).")

    if failures:
        print(f"Credential checks completed with {failures} failure(s).")
        return 1
    print("All provider credential checks passed. No credentials were printed.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
