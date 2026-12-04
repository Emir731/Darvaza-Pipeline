"""Process pre-computed Sentinel-1 RTC COGs over Darvaza.

The input collection is already radiometrically terrain corrected upstream by
Microsoft Planetary Computer. This script verifies its asset/grid metadata,
clips VV/VH, converts linear power to dB, and creates reproducible summaries.
It does not pretend to recalibrate GRD scenes or independently validate geology.
"""
from __future__ import annotations
import json, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.mask import mask
from rasterio.shutil import copy as rio_copy
from rasterio.warp import transform_geom
from shapely.geometry import box, mapping

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config/darvaza-aoi.json").read_text())
OUT = Path(os.getenv("RTC_OUTPUT", "build/sentinel1-rtc"))
DAYS_BACK = max(1, min(int(os.getenv("DAYS_BACK", "730")), 20000))
MAX_SCENES = max(1, min(int(os.getenv("MAX_SCENES", "1000")), 1000))
BBOX = CFG["bbox_wgs84"]
AOI = mapping(box(*BBOX))


def existing_processed_scene_ids(source_id: str, version_prefix: str) -> set[str]:
    manifest_path = os.getenv("EXISTING_MANIFEST")
    if not manifest_path:
        return set()
    path = Path(manifest_path)
    if not path.is_file():
        raise FileNotFoundError(f"EXISTING_MANIFEST does not exist: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        str(row.get("scene_id"))
        for row in data.get("observations", [])
        if row.get("source_id") == source_id
        and row.get("processed_at")
        and str(row.get("processing_version", "")).startswith(version_prefix)
        and row.get("scene_id")
    }
\nCATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1"

def power_to_db(power):
    values = np.asarray(power, dtype=np.float32)
    valid = np.isfinite(values) & (values > 0)
    out = np.full(values.shape, np.nan, dtype=np.float32)
    out[valid] = 10.0 * np.log10(values[valid])
    return out, valid

def select_items(items):
    candidates = []
    for item in items:
        props = item.properties
        pols = set(str(x).upper() for x in props.get("sar:polarizations", []))
        if props.get("sar:instrument_mode") not in (None, "IW"):
            continue
        if not {"VV", "VH"}.issubset(pols):
            continue
        if not {"vv", "vh"}.issubset(item.assets):
            continue
        candidates.append(item)
    candidates.sort(key=lambda x: x.datetime or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    # Preserve all distinct acquisitions. Do not discard scenes merely because
    # they share an orbit/month: that would make the historical archive incomplete.
    return candidates[:MAX_SCENES]

def read_asset(asset, geom):
    with rasterio.open(asset.href) as src:
        if src.crs is None:
            raise ValueError("RTC asset has no CRS")
        clipped, transform = mask(src, [transform_geom("EPSG:4326", src.crs, geom)], crop=True, filled=False)
        return clipped[0], transform, src.crs

def write_cog(values, valid, transform, crs, path, tags):
    tmp = path.with_name(path.stem + "_tmp.tif")
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = {"driver":"GTiff","height":values.shape[0],"width":values.shape[1],
               "count":1,"dtype":"float32","crs":crs,"transform":transform,
               "nodata":-9999.0,"compress":"deflate","tiled":True}
    try:
        with rasterio.open(tmp,"w",**profile) as dst:
            dst.write(np.where(valid,values,-9999.0).astype("float32"),1)
            dst.update_tags(**tags)
        rio_copy(tmp,path,driver="COG",compress="DEFLATE",blocksize=512,overview_resampling="AVERAGE")
    finally:
        tmp.unlink(missing_ok=True)
    with rasterio.open(path) as ds:
        assert ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
        assert ds.crs is not None and ds.nodata == -9999.0 and ds.count == 1

def write_preview(values, valid, path, title, lo=-30, hi=5):
    fig, ax = plt.subplots(figsize=(7,6), dpi=140)
    image = ax.imshow(np.ma.masked_where(~valid, values), cmap="gray", vmin=lo, vmax=hi)
    ax.set_title(title); ax.set_axis_off()
    fig.colorbar(image, ax=ax, fraction=.046, label="Backscatter (dB)")
    fig.tight_layout(); fig.savefig(path,bbox_inches="tight"); plt.close(fig)

def process(item):
    signed = planetary_computer.sign(item)
    vv_ma, transform, crs = read_asset(signed.assets["vv"], AOI)
    vh_ma, vh_transform, vh_crs = read_asset(signed.assets["vh"], AOI)
    if vv_ma.shape != vh_ma.shape or transform != vh_transform or crs != vh_crs:
        raise ValueError("VV/VH clipped grids do not match")
    vv, vv_ok = power_to_db(vv_ma.filled(np.nan))
    vh, vh_ok = power_to_db(vh_ma.filled(np.nan))
    valid = vv_ok & vh_ok & np.isfinite(vv) & np.isfinite(vh)
    if valid.mean() < .20:
        raise ValueError(f"Only {valid.mean()*100:.2f}% valid dual-pol pixels")
    ratio = vh - vv
    date = item.datetime.date().isoformat()
    stem = item.id.replace("/", "_")
    props = item.properties
    orbit = props.get("sat:relative_orbit")
    direction = props.get("sat:orbit_state")
    out = OUT / stem
    products = {}
    for key, values, units, lo, hi in (
        ("vv_db", vv, "dB", -30, 5),
        ("vh_db", vh, "dB", -40, 0),
        ("vh_vv_ratio_db", ratio, "dB", -25, 5),
    ):
        cog = out / f"{key}.tif"; preview = out / f"{key}.png"
        tags = {"product":key.upper(),"units":units,"source_scene_id":item.id,
                "source_collection":"sentinel-1-rtc","rtc_status":"upstream_radiometric_terrain_corrected",
                "scientific_status":"exploratory_not_independently_validated",
                "orbit_direction":str(direction),"relative_orbit":str(orbit)}
        write_cog(values, valid, transform, crs, cog, tags)
        write_preview(values, valid, preview, f"Darvaza · Sentinel-1 RTC {key} · {date}", lo, hi)
        products[key] = {
            "cog":str(cog.relative_to(OUT)).replace("\\","/"),
            "preview":str(preview.relative_to(OUT)).replace("\\","/"),
            "valid_pixel_pct":round(float(valid.mean()*100),2),
            "median":round(float(np.nanmedian(values[valid])),3),
            "p10":round(float(np.nanpercentile(values[valid],10)),3),
            "p90":round(float(np.nanpercentile(values[valid],90)),3),
            "units":units,
        }
    return {
        "scene_id":item.id,"source_id":"sentinel-1-rtc","acquired_at":item.datetime.isoformat().replace("+00:00","Z"),
        "relative_orbit":orbit,"orbit_state":direction,"platform":props.get("platform"),
        "valid_pixel_pct":round(float(valid.mean()*100),2),"crs":crs.to_string(),
        "resolution_m":float(item.properties.get("gsd") or 10),
        "rtc_provider":"Microsoft Planetary Computer Sentinel-1 RTC (upstream calibrated and terrain corrected)",
        "products":products,
    }

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    end=datetime.now(timezone.utc); start=end-timedelta(days=DAYS_BACK)
    catalog=Client.open(CATALOG,modifier=planetary_computer.sign_inplace)
    search=catalog.search(collections=["sentinel-1-rtc"],bbox=BBOX,
        datetime=f"{start.date().isoformat()}/{end.date().isoformat()}",limit=500)
    existing = existing_processed_scene_ids("sentinel-1-rtc", "darvaza-s1-rtc/")
    items=select_items([item for item in search.items() if item.id not in existing])
    if not items:
        report={"generated_at":end.isoformat(),"collection":"sentinel-1-rtc","aoi":CFG["name"],
          "method":"Upstream RTC COGs; local AOI clip; linear-power to dB; dual-pol summaries",
          "rtc_is_upstream":True,"processed_count":0,"failed_count":0,"results":[],"failures":[],
          "limitations":["No unprocessed Sentinel-1 RTC scenes were found in the requested lookback window."]}
        (OUT/"sentinel1-rtc-report.json").write_text(json.dumps(report,indent=2)+"\\n")
        print("NO NEW SENTINEL-1 RTC SCENES: existing acquisitions are already processed.")
        return
    results=[]; failures=[]
    for item in items:
        try:
            results.append(process(item))
            print(f"OK RTC {item.id}")
        except Exception as exc:
            failures.append({"scene_id":item.id,"error":f"{type(exc).__name__}: {str(exc)[:240]}"})
            print(f"SKIP RTC {item.id}: {type(exc).__name__}")
    report={"generated_at":end.isoformat(),"collection":"sentinel-1-rtc","aoi":CFG["name"],
            "method":"Upstream RTC COGs; local AOI clip; linear-power to dB; dual-pol summaries",
            "rtc_is_upstream":True,"processed_count":len(results),"failed_count":len(failures),
            "results":results,"failures":failures,
            "limitations":["RTC calibration and terrain correction were performed by the source provider, not repeated locally.",
              "VV/VH backscatter is not a crater-temperature measurement.",
              "No crater-boundary segmentation or area estimate is inferred from SAR alone.",
              "Products remain exploratory until independently validated."]}
    (OUT/"sentinel1-rtc-report.json").write_text(json.dumps(report,indent=2)+"\n")
    if not results: raise RuntimeError("No Sentinel-1 RTC scenes passed raster validation")
    print(f"REPORT: {len(results)} RTC scenes; {sum(len(x['products']) for x in results)} COG products; {len(failures)} skipped")
if __name__=="__main__": main()
