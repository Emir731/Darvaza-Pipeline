#!/usr/bin/env python3
"""Independent, provenance-preserving backups for the remaining national geography modules.

Each source is retained separately. Cross-source comparisons are reported only
where the physical measurement and observation window are compatible.
"""
from __future__ import annotations
import json, os, re, shutil, tempfile, zipfile
from datetime import datetime, timezone
from functools import lru_cache
import time
from pathlib import Path
import requests
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling
from rasterio.shutil import copy as rio_copy
from shapely.geometry import shape, mapping, box
from shapely.ops import unary_union
import planetary_computer
from pystac_client import Client

ROOT = Path(os.getenv("DATA_REPO", "data-source"))
OUT = Path(os.getenv("REMAINING_OUTPUT", "build/module-backups"))
CATALOG_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
NOW = datetime.now(timezone.utc)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Darvaza-Watch-Research-Pipeline/1.0 (open data attribution)"})

# Explicit broad crosswalks. IO LULC V2 uses values 1, 2, 4, 5, 7, 8, 9,
# 10 and 11; 10 is clouds/no-information and is excluded from comparison.
WORLD_COVER_TO_BROAD_CLASS = {
    10: 2, 20: 2, 95: 2, 30: 3, 100: 3, 40: 4,
    50: 5, 60: 6, 70: 7, 80: 1, 90: 8,
}
IO_LULC_TO_BROAD_CLASS = {
    1: 1, 2: 2, 4: 8, 5: 4, 7: 5, 8: 6, 9: 7, 11: 3,
}

def load_boundary(path=None):
    path = Path(path or ROOT / "geography/assets/turkmenistan-adm0.geojson")
    if not path.exists():
        path = ROOT / "geography/turkmenistan-boundary.geojson"
    data = json.loads(path.read_text(encoding="utf-8"))
    feats = data.get("features") or ([data] if data.get("type") == "Feature" else [])
    geoms = [shape(x["geometry"]) for x in feats if x.get("geometry")]
    if not geoms:
        raise RuntimeError("Turkmenistan boundary GeoJSON contains no polygon")
    return unary_union(geoms)

def download(url, path, min_bytes=1000):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size >= min_bytes:
        return path
    tmp = path.with_suffix(path.suffix + ".part")
    with SESSION.get(url, stream=True, timeout=(30, 240)) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_content(1024 * 1024):
                if chunk: f.write(chunk)
    if tmp.stat().st_size < min_bytes:
        raise RuntimeError(f"Download too small: {url}")
    tmp.replace(path)
    return path

def extract_zip(path, target):
    target = Path(target); target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        z.extractall(target)
    return target

def find_shp(folder, preferred):
    files = list(Path(folder).rglob("*.shp"))
    for name in preferred:
        hit = next((p for p in files if p.name.lower() == name.lower()), None)
        if hit: return hit
    if len(files) == 1: return files[0]
    raise RuntimeError(f"Cannot identify shapefile in {folder}: {[p.name for p in files[:20]]}")

def clipped_gdf(path, boundary):
    gdf = gpd.read_file(path)
    if gdf.crs is None: raise RuntimeError(f"Vector source has no CRS: {path}")
    gdf = gdf.to_crs("EPSG:4326")
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    return gpd.clip(gdf, gpd.GeoDataFrame(geometry=[boundary], crs="EPSG:4326"))

def save_vector(gdf, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(path, driver="GeoJSON")

def length_km(gdf):
    if gdf.empty: return 0.0
    return float(gdf.to_crs("EPSG:6933").geometry.length.sum() / 1000.0)

def vector_overlap_metrics(primary, backup, tolerance_m=500):
    if primary.empty or backup.empty:
        return {"status":"insufficient_features","primary_features":len(primary),"backup_features":len(backup)}
    p = primary.to_crs("EPSG:6933").geometry
    b = backup.to_crs("EPSG:6933").geometry
    p_union = unary_union(list(p)); b_union = unary_union(list(b))
    p_len = float(sum(g.length for g in p))
    b_len = float(sum(g.length for g in b))
    p_match = float(p_union.intersection(b_union.buffer(tolerance_m)).length)
    b_match = float(b_union.intersection(p_union.buffer(tolerance_m)).length)
    return {
        "status":"compared_with_tolerance_not_ground_truth",
        "tolerance_m":tolerance_m,
        "primary_total_length_km":round(p_len/1000,3),
        "backup_total_length_km":round(b_len/1000,3),
        "primary_length_within_backup_buffer_pct":round(100*p_match/p_len,2) if p_len else None,
        "backup_length_within_primary_buffer_pct":round(100*b_match/b_len,2) if b_len else None,
    }

def process_rivers(boundary):
    out = OUT/"rivers"; out.mkdir(parents=True,exist_ok=True)
    hydro_zip = download("https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_eu_shp.zip",out/"hydrorivers-europe-middle-east.zip",1000000)
    hydro_dir = extract_zip(hydro_zip,out/"hydrorivers-source")
    hydro_path = find_shp(hydro_dir,["HydroRIVERS_v10_eu.shp","HydroRIVERS_v10_eu_lev05.shp"])
    west,south,east,north=boundary.bounds
    query=f'[out:json][timeout:180];way["waterway"~"^(river|canal|stream|drain|ditch)$"]({south},{west},{north},{east});out geom;'
    payload=None; errors=[]
    for endpoint in ["https://overpass-api.de/api/interpreter","https://overpass.kumi.systems/api/interpreter"]:
        try:
            response=SESSION.post(endpoint,data={"data":query},timeout=(30,240))
            response.raise_for_status()
            payload=response.json()
            if payload.get("remark"): raise RuntimeError(payload["remark"])
            if not isinstance(payload.get("elements"),list): raise RuntimeError("Overpass response has no elements array")
            (out/"osm-overpass-response.json").write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
            break
        except Exception as exc:
            errors.append(f"{endpoint}: {type(exc).__name__}: {str(exc)[:180]}")
    fallback_used=False
    if payload is None:
        # Overpass is intermittently rate-limited. Reuse the last published OSM
        # extract as a dated fallback, then re-clip it to this run's boundary.
        fallback_url="https://huggingface.co/datasets/drake31/darvaza-watch-data/resolve/main/geography/assets/turkmenistan-waterways.geojson?download=true"
        try:
            fallback_response=SESSION.get(fallback_url,timeout=(30,180)); fallback_response.raise_for_status()
            fallback_payload=fallback_response.json()
            if fallback_payload.get("type")!="FeatureCollection" or not fallback_payload.get("features"):
                raise RuntimeError("Published OSM fallback is not a populated FeatureCollection")
            osm_raw=gpd.GeoDataFrame.from_features(fallback_payload["features"],crs="EPSG:4326")
            osm=gpd.clip(osm_raw,gpd.GeoDataFrame(geometry=[boundary],crs="EPSG:4326"))
            if osm.empty: raise RuntimeError("Published OSM fallback has no features inside the national boundary")
            fallback_used=True
            print(f"RIVERS: re-used and re-clipped {len(osm)} previously published OSM features; source retrieval date remains in fallback metadata.",flush=True)
        except Exception as fallback_exc:
            raise RuntimeError("All OSM Overpass endpoints and published OSM fallback failed: "+" | ".join(errors)+" | fallback: "+str(fallback_exc)) from fallback_exc
    if payload is None and not fallback_used:
        raise RuntimeError("No OSM waterway payload available")
    osm_rows=[]; osm_geoms=[]
    from shapely.geometry import LineString
    if not fallback_used:
        for element in payload["elements"]:
            points=element.get("geometry") or []
            if element.get("type")!="way" or len(points)<2: continue
            coords=[(p["lon"],p["lat"]) for p in points if "lon" in p and "lat" in p]
            if len(coords)<2: continue
            osm_rows.append({"osm_way_id":element.get("id"),"waterway":(element.get("tags") or {}).get("waterway"),"name":(element.get("tags") or {}).get("name"),"tags":json.dumps(element.get("tags") or {},ensure_ascii=False)})
            osm_geoms.append(LineString(coords))
        if not osm_geoms: raise RuntimeError("OSM Overpass returned no waterway line geometries")
    if not fallback_used:
        osm_raw=gpd.GeoDataFrame(osm_rows,geometry=osm_geoms,crs="EPSG:4326")
        osm = gpd.clip(osm_raw,gpd.GeoDataFrame(geometry=[boundary],crs="EPSG:4326"))
    hydro = clipped_gdf(hydro_path,boundary)
    save_vector(hydro,out/"hydrorivers-clipped.geojson")
    save_vector(osm,out/"osm-waterways-clipped.geojson")
    metrics = vector_overlap_metrics(osm,hydro,500)
    report = {
        "schema_version":"1.0.0","module_id":"rivers","generated_at":NOW.isoformat(),
        "primary":{"id":"OSM_WATERWAYS","provider":"OpenStreetMap","extract":"OpenStreetMap Overpass API; when unavailable, the previously published OSM extract is re-clipped to the official national boundary","fallback_reused":fallback_used,"overpass_errors":errors if fallback_used else []},
        "backup":{"id":"HYDRORIVERS","provider":"HydroSHEDS","version":"1.0","download":"Europe and Middle East regional shapefile"},
        "primary_features":len(osm),"backup_features":len(hydro),
        "primary_total_length_km":round(length_km(osm),3),
        "backup_total_length_km":round(length_km(hydro),3),
        "comparison":metrics,
        "quality":{"both_sources_intersect_country":bool(len(osm)>0 and len(hydro)>0),"geometry_validity_primary_pct":round(100*float(osm.is_valid.mean()),2) if len(osm) else 0,"geometry_validity_backup_pct":round(100*float(hydro.is_valid.mean()),2) if len(hydro) else 0},
        "limitations":["HydroRIVERS is a model-derived network with a documented minimum catchment/flow threshold; it omits smaller channels.","OSM is community-mapped and has different inclusion rules. Length and buffer overlap are structural cross-checks, not discharge validation.","Neither source measures current river flow or water volume."],
        "outputs":["hydrorivers-clipped.geojson","osm-waterways-clipped.geojson"]
    }
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    if len(hydro)==0 or len(osm)==0: raise RuntimeError("River source returned no clipped features for one or both datasets")
    print("RIVERS",json.dumps({"primary":len(osm),"backup":len(hydro),"comparison":metrics}))
    return report

def hillshade(z, dx_m, dy_m, azimuth=315.0, altitude=45.0):
    z=np.asarray(z,dtype=np.float32)
    gy,gx=np.gradient(z,dy_m,dx_m)
    slope=np.arctan(np.hypot(gx,gy))
    aspect=np.arctan2(-gx,gy)
    az=np.deg2rad(360.0-azimuth); alt=np.deg2rad(altitude)
    hs=np.sin(alt)*np.cos(slope)+np.cos(alt)*np.sin(slope)*np.cos(az-aspect)
    return np.clip(hs,0,1).astype(np.float32)

def process_topography(boundary):
    out=OUT/"topography"; dem_dir=OUT/"topography-dem"
    out.mkdir(parents=True,exist_ok=True)
    west,south,east,north=boundary.bounds
    width,height=720,540
    transform=from_origin(west,north,(east-west)/width,(north-south)/height)
    inside=geometry_mask([mapping(boundary)],out_shape=(height,width),transform=transform,invert=True)

    # Esri is kept as a rendered visual reference, never treated as elevation.
    esri_url="https://services.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade/MapServer/export"
    params={"bbox":f"{west},{south},{east},{north}","bboxSR":"4326","imageSR":"4326","size":f"{width},{height}","format":"png32","f":"json","transparent":"false"}
    response=SESSION.get(esri_url,params=params,timeout=180); response.raise_for_status()
    metadata=response.json()
    if metadata.get("error"): raise RuntimeError(f"Esri MapServer export error: {metadata['error']}")
    href=metadata.get("href"); extent=metadata.get("extent") or {}
    if not href or not all(k in extent for k in ("xmin","ymin","xmax","ymax")):
        raise RuntimeError(f"Esri MapServer export omitted image href/extent: {metadata}")
    image_response=SESSION.get(href,timeout=180); image_response.raise_for_status()
    from rasterio.io import MemoryFile
    from rasterio.transform import from_bounds
    with MemoryFile(image_response.content) as mem:
        with mem.open() as src:
            esri=src.read(); ew,eh=src.width,src.height
    esri_transform=from_bounds(float(extent["xmin"]),float(extent["ymin"]),float(extent["xmax"]),float(extent["ymax"]),ew,eh)
    esri_gray=(0.2126*esri[0]+0.7152*esri[1]+0.0722*esri[2]).astype(np.float32) if esri.shape[0]>=3 else esri[0].astype(np.float32)
    esri_aligned=np.full((height,width),np.nan,dtype=np.float32)
    reproject(esri_gray,esri_aligned,src_transform=esri_transform,src_crs="EPSG:4326",dst_transform=transform,dst_crs="EPSG:4326",resampling=Resampling.bilinear)
    esri_aligned[~inside]=np.nan
    esri_cog=out/"esri-world-hillshade-context.tif"
    write_cog(esri_aligned,transform,esri_cog,{"source":"Esri World Hillshade MapServer","role":"visual_context_only","not_elevation":True})

    # Process the primary Copernicus DEM and both independent DEM backups on
    # one national grid. Every source remains a separate raster.
    source_specs=[
        ("cop-dem-glo-30-primary","primary","Copernicus DEM GLO-30"),
        ("nasadem","backup","NASADEM"),
        ("alos-dem","backup","ALOS World 3D"),
    ]
    dem_arrays={}; rows=[]
    dx=max(1.0,111320*np.cos(np.deg2rad((north+south)/2))*(east-west)/width)
    dy=max(1.0,111320*(north-south)/height)
    for sid,role,label in source_specs:
        dem_path=dem_dir/f"{sid}.tif"
        if not dem_path.exists():
            rows.append({"source_id":sid,"role":role,"name":label,"status":"missing_dem_output"})
            continue
        try:
            with rasterio.open(dem_path) as src:
                if src.crs is None: raise RuntimeError(f"{sid} DEM has no CRS")
                dem=np.full((height,width),np.nan,dtype=np.float32)
                reproject(source=rasterio.band(src,1),destination=dem,
                          src_transform=src.transform,src_crs=src.crs,src_nodata=src.nodata,
                          dst_transform=transform,dst_crs="EPSG:4326",dst_nodata=np.nan,
                          resampling=Resampling.bilinear,num_threads=2)
                source_crs=src.crs.to_string()
                source_nodata=(float(src.nodata) if src.nodata is not None and np.isfinite(src.nodata) else None)
            valid=inside&np.isfinite(dem)
            if int(valid.sum())<10000: raise RuntimeError(f"Only {int(valid.sum())} valid national-grid pixels")
            dem_clean=np.where(valid,dem,np.nan).astype(np.float32)
            dem_arrays[sid]=dem_clean
            elevation_cog=out/f"{sid}-elevation.tif"
            write_cog(dem_clean,transform,elevation_cog,{"source_id":sid,"measurement":"elevation","source_crs":source_crs,"source_nodata":source_nodata,"comparison_grid":"national_720x540_EPSG4326"})
            filled=np.where(valid,dem,float(np.nanmedian(dem[valid])))
            hs=hillshade(filled,dx,dy); hs[~valid]=np.nan
            hillshade_cog=out/f"{sid}-derived-hillshade.tif"
            write_cog(hs,transform,hillshade_cog,{"source_id":sid,"derived_product":"hillshade","azimuth":315,"altitude":45,"measurement":"derived_visualization"})
            rows.append({"source_id":sid,"role":role,"name":label,"status":"processed",
                         "valid_pixels":int(valid.sum()),"coverage_fraction":round(float(valid.sum()/inside.sum()),4),
                         "elevation_cog":elevation_cog.name,"hillshade_cog":hillshade_cog.name,
                         "source_crs":source_crs,"source_nodata":source_nodata})
        except Exception as exc:
            rows.append({"source_id":sid,"role":role,"name":label,"status":"processing_failed",
                         "error":f"{type(exc).__name__}: {str(exc)[:400]}"})

    pairwise=[]; first_difference=None
    for (a_id,a),(b_id,b) in __import__("itertools").combinations(dem_arrays.items(),2):
        ok=inside&np.isfinite(a)&np.isfinite(b)
        if int(ok.sum())<10000:
            pairwise.append({"source_a":a_id,"source_b":b_id,"status":"insufficient_overlap","overlap_pixels":int(ok.sum())})
            continue
        delta=b[ok].astype(np.float64)-a[ok].astype(np.float64)
        diff=np.full((height,width),np.nan,dtype=np.float32); diff[ok]=delta.astype(np.float32)
        diff_name=f"{b_id}-minus-{a_id}-elevation-difference.tif"
        diff_path=out/diff_name
        write_cog(diff,transform,diff_path,{"measurement":"elevation_difference","formula":f"{b_id} minus {a_id}","units":"metres","caveat":"Pairwise product comparison only; vertical datum and DSM/DTM semantics are not harmonized."})
        if first_difference is None: first_difference=diff_name
        abs_delta=np.abs(delta)
        pairwise.append({"source_a":a_id,"source_b":b_id,"status":"same_measurement_pairwise_dem_comparison_review_pending",
                         "overlap_pixels":int(ok.sum()),"bias_b_minus_a_m":round(float(np.mean(delta)),3),
                         "mae_m":round(float(np.mean(abs_delta)),3),"rmse_m":round(float(np.sqrt(np.mean(delta**2))),3),
                         "absolute_difference_p50_m":round(float(np.percentile(abs_delta,50)),3),
                         "absolute_difference_p90_m":round(float(np.percentile(abs_delta,90)),3),
                         "absolute_difference_p95_m":round(float(np.percentile(abs_delta,95)),3),
                         "difference_cog":diff_name,
                         "caveat":"Screening comparison only; vertical datums and DSM/DTM semantics are not harmonized."})

    primary_row=next((x for x in rows if x.get("role")=="primary"),None)
    backup_rows=[x for x in rows if x.get("role")=="backup"]
    successful_pairs=[x for x in pairwise if x.get("status")=="same_measurement_pairwise_dem_comparison_review_pending"]
    comparison={"status":"same_measurement_pairwise_dem_comparison_review_pending" if successful_pairs else "not_comparable",
                "pairwise_comparisons":pairwise,"difference_cog":first_difference,
                "policy":"Only elevation rasters are compared. Esri's rendered hillshade is not numerically compared with DEM elevation or hillshade intensity."}
    report={"schema_version":"1.2.0","module_id":"topography","generated_at":NOW.isoformat(),
            "primary":{"id":"ESRI_WORLD_HILLSHADE","provider":"Esri","role":"visual_reference_only","measurement":"rendered hillshade; not elevation","cog":esri_cog.name},
            "elevation_model_primary":primary_row,"backups":backup_rows,"dem_sources":rows,
            "comparison":comparison,
            "comparison_policy":"Copernicus, NASADEM and ALOS elevation products are processed separately on one grid and compared pairwise. Esri hillshade remains visual context only.",
            "limitations":["DEM products may use different vertical references and surface semantics; values are not datum-harmonized.",
                           "Pairwise differences are screening diagnostics, not vertical accuracy validation.",
                           "The national 720 × 540 grid is a summary grid, not native 30 m resolution.",
                           "Esri World Hillshade is a rendered visualization and is never treated as an elevation surface."]}
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    if not primary_row or primary_row.get("status")!="processed":
        raise RuntimeError("Copernicus DEM primary did not pass topography processing")
    if len([x for x in backup_rows if x.get("status")=="processed"])<2:
        raise RuntimeError("Both NASADEM and ALOS backups must pass topography processing")
    if not successful_pairs:
        raise RuntimeError("No pairwise DEM comparison passed the overlap gate")
    print("TOPOGRAPHY",json.dumps({"dem_sources":rows,"pairwise_comparisons":pairwise}))
    return report

@lru_cache(maxsize=1)
def get_catalog():
    # The public STAC endpoint intermittently returns HTML gateway/403 pages
    # instead of JSON. Configure transport retries and reuse one unsigned STAC
    # client. Sign each raster item inside its own guarded processing block so
    # a SAS-token service hiccup cannot abort the entire catalog pagination.
    return Client.open(CATALOG_URL)

def stac_items(catalog,collection,aoi,start,end,limit=30,query=None):
    last_error = None
    for attempt in range(5):
        try:
            search=catalog.search(collections=[collection],intersects=mapping(aoi),datetime=f"{start}/{end}",limit=limit,query=query)
            items=list(search.items())
            return sorted(items,key=lambda x:x.datetime or datetime.min.replace(tzinfo=timezone.utc),reverse=True)
        except Exception as exc:
            last_error = exc
            if attempt == 4:
                break
            delay = min(60, 3 * (2 ** attempt))
            print(f"STAC RETRY {collection} {attempt + 1}/4 after {type(exc).__name__}: {str(exc)[:180]}; waiting {delay}s", flush=True)
            time.sleep(delay)
            # Re-open the endpoint after a failed pagination/session response.
            try:
                catalog = Client.open(CATALOG_URL)
            except Exception:
                pass
    raise RuntimeError(f"STAC search failed for collection={collection}, interval={start}/{end} after retries: {type(last_error).__name__}: {str(last_error)[:500]}") from last_error

def find_asset(item,keys):
    for key in keys:
        if key in item.assets: return item.assets[key]
    raise RuntimeError(f"{item.id}: none of assets {keys} available; found {list(item.assets)}")

def rasterio_env_options(href):
    """Allow unsigned reads only for explicitly public S3 assets."""
    return {"AWS_NO_SIGN_REQUEST": "YES"} if str(href).startswith("s3://") else {}

def raster_to_grid(asset,transform,width,height,crs="EPSG:4326",resampling=Resampling.bilinear,apply_scale=False):
    # Earth Search exposes public COGs as s3:// URIs. Rasterio otherwise tries
    # signing those requests with AWS credentials that the public dataset does
    # not require (and that this workflow intentionally does not store).
    with rasterio.Env(**rasterio_env_options(asset.href)):
        with rasterio.open(asset.href) as src:
            dest=np.full((height,width),np.nan,dtype=np.float32)
            reproject(source=rasterio.band(src,1),destination=dest,src_transform=src.transform,src_crs=src.crs,src_nodata=src.nodata,dst_transform=transform,dst_crs=crs,dst_nodata=np.nan,resampling=resampling)
            if apply_scale:
                bands=asset.extra_fields.get("raster:bands") or [{}]
                scale=float(bands[0].get("scale",1.0)); offset=float(bands[0].get("offset",0.0))
                dest=dest*scale+offset
            return dest,src.nodata,src.crs.to_string() if src.crs else None

def write_cog(array,transform,path,tags,crs="EPSG:4326"):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    a=np.asarray(array,dtype=np.float32); raw=path.with_name(path.stem+"_raw.tif")
    profile={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,"dtype":"float32","crs":crs,"transform":transform,"nodata":-9999.0,"compress":"deflate","tiled":True}
    try:
        with rasterio.open(raw,"w",**profile) as dst:
            dst.write(np.where(np.isfinite(a),a,-9999).astype("float32"),1); dst.update_tags(**{str(k):str(v) for k,v in tags.items()})
        rio_copy(raw,path,driver="COG",compress="DEFLATE",blocksize=256,overview_resampling="NEAREST")
    finally: raw.unlink(missing_ok=True)
    with rasterio.open(path) as ds:
        if ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT")!="COG": raise RuntimeError(f"Not a COG: {path}")
    return path

def process_landcover(boundary):
    out=OUT/"land-cover"; out.mkdir(parents=True,exist_ok=True)
    catalog=get_catalog()
    # ESA WorldCover 2021 is the primary; IO LULC is an independent 2021 classification backup.
    west,south,east,north=boundary.bounds; width,height=720,540
    transform=from_origin(west,north,(east-west)/width,(north-south)/height)
    inside=geometry_mask([mapping(boundary)],out_shape=(height,width),transform=transform,invert=True)
    source_specs=[
        ("primary","esa-worldcover",["map","data"],"2021-01-01/2021-12-31"),
        ("backup","io-lulc-annual-v02",["data","map","classification"],"2021-01-01/2021-12-31"),
    ]
    outputs=[]; arrays={}
    for role,collection,asset_keys,date_range in source_specs:
        start,end=date_range.split("/")
        items=stac_items(catalog,collection,boundary,start,end,limit=200)
        if not items:
            outputs.append({"role":role,"collection":collection,"status":"no_stac_items"}); continue
        # Mosaic every intersecting source tile on one target grid; one item is not national coverage.
        arr=np.full((height,width),np.nan,dtype=np.float32)
        used=[]; crs_seen=[]
        for item in items:
            try:
                signed_item=planetary_computer.sign(item)
                asset=find_asset(signed_item,asset_keys)
                tile,_,source_crs=raster_to_grid(asset,transform,width,height,resampling=Resampling.nearest)
                fill=inside&np.isfinite(tile)&(tile>0)&~np.isfinite(arr)
                arr[fill]=tile[fill]
                crs_seen.append(source_crs)
                used.append(item.id)
            except Exception as exc:
                print(f"LANDCOVER TILE SKIP {item.id}: {type(exc).__name__}: {str(exc)[:160]}")
        valid=inside&np.isfinite(arr)&(arr>0)
        if int(valid.sum())<1000:
            outputs.append({"role":role,"collection":collection,"status":"insufficient_valid_pixels","valid_pixels":int(valid.sum()),"items_seen":len(items)}); continue
        out_file=out/f"{role}-{collection}-2021.tif"
        write_cog(arr,transform,out_file,{"source_collection":collection,"source_items":";".join(used[:50]),"source_item_count":len(used),"native_product":"categorical_land_cover","source_crs":";".join(sorted(set(str(x) for x in crs_seen))),"resampling":"nearest"})
        values,counts=np.unique(arr[valid].astype(np.int32),return_counts=True)
        hist={str(int(v)):int(n) for v,n in zip(values,counts)}
        arrays[role]=arr
        outputs.append({"role":role,"collection":collection,"status":"downloaded_processed","item_count":len(used),"item_ids":used[:100],"source_crs":sorted(set(str(x) for x in crs_seen)),"valid_pixels":int(valid.sum()),"coverage_fraction":round(float(valid.sum()/inside.sum()),4),"class_pixel_counts":hist,"cog":out_file.name})
    comparison={"status":"not_comparable","reason":"One or both categorical sources were unavailable"}
    if "primary" in arrays and "backup" in arrays:
        p=arrays["primary"]; b=arrays["backup"]; ok=inside&np.isfinite(p)&np.isfinite(b)
        # Explicit broad crosswalk. These groups are approximate and intentionally
        # avoid claiming detailed class equivalence between the two classifiers.
        pc=np.full(p.shape,-1,dtype=np.int16); bc=np.full(b.shape,-1,dtype=np.int16)
        for src,dst in WORLD_COVER_TO_BROAD_CLASS.items(): pc[p==src]=dst
        for src,dst in IO_LULC_TO_BROAD_CLASS.items(): bc[b==src]=dst
        ok &= (pc>0)&(bc>0)
        labels={1:"water",2:"woody_cover",3:"herbaceous_cover",4:"cropland",5:"built_up",6:"bare_or_sparse",7:"snow_ice",8:"wetland"}
        confusion={}
        for a in sorted(labels):
            confusion[labels[a]]={}
            for z in sorted(labels):
                confusion[labels[a]][labels[z]]=int(((pc==a)&(bc==z)&ok).sum())
        pshare={labels[k]:round(100*float(((pc==k)&ok).sum())/max(1,int(ok.sum())),2) for k in labels}
        bshare={labels[k]:round(100*float(((bc==k)&ok).sum())/max(1,int(ok.sum())),2) for k in labels}
        agree=int(((pc==bc)&ok).sum())
        comparison={"status":"compared_after_documented_broad_class_crosswalk","overlap_pixels":int(ok.sum()),"broad_class_agreement_pct":round(100*agree/max(1,int(ok.sum())),2),"worldcover_grid_share_pct":pshare,"io_lulc_grid_share_pct":bshare,"confusion_counts":confusion,"crosswalk":labels,"warning":"Broad classes combine unlike native legend categories (e.g. shrub/tree and grass/rangeland); this is a screening comparison, not a formal accuracy assessment."}
    report={"schema_version":"1.0.0","module_id":"land-cover","generated_at":NOW.isoformat(),"sources":outputs,"comparison":comparison,"limitations":["Products use different classification legends and training data; both rely on Sentinel-2 imagery, so this is a classifier/product cross-check rather than an independent sensor validation.",
"Only 2021 observations are included in the products labelled 2021; cloud/no-information pixels are excluded from class agreement.","No pixel accuracy claim is made from numeric class-code equality.","The 720×540 national grid is a summary grid and not native 10 m output."]}
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    if not any(x.get("role")=="backup" and x.get("status")=="downloaded_processed" and x.get("coverage_fraction",0)>=0.8 for x in outputs):
        raise RuntimeError("No independent land-cover backup passed the 80% national coverage gate")
    print("LAND COVER",json.dumps(outputs))
    return report

def jrc_tile_names(bounds):
    """Return JRC 10-degree zone IDs covering (west, south, east, north)."""
    west,south,east,north=bounds
    lons=sorted({int(np.floor(west/10)*10),int(np.floor((east-1e-9)/10)*10)})
    # Latitude labels are the tile's north-west edge: 50N spans 40N-50N.
    lats=sorted({int(np.ceil((north-1e-9)/10)*10),int(np.ceil((south+1e-9)/10)*10)},reverse=True)
    def label(value,positive,negative):
        return f"{value}{positive}" if value>=0 else f"{abs(value)}{negative}"
    return [f"{label(lon,'E','W')}_{label(lat,'N','S')}" for lon in lons for lat in lats]

# Re-run source-level QA after the non-finite DEM and zero-coverage JRC handling fixes.
def jrc_monthly_urls(tile, year=2024, month=12):
    """Use the documented JRC V1.5 download endpoint, then public mirrors."""
    filename=f"monthlyhistory_{tile}_v1_5_{year}_{month:02d}.tif"
    return [
        f"https://s3.waw4-1.cloudferro.com/swift/v1/global-surface-water/download2024/monthlyhistory/VER1-5/{year}/{year}_{month:02d}/{filename}",
        f"https://data.source.coop/epoch/jrc-global-surface-water-monthly/v1_5/{year}/{year}_{month:02d}/{filename}",
        f"https://s3.waw4-1.cloudferro.com/swift/v1/global-surface-water/MonthlyHistory/{year}/{year}_{month:02d}/{filename}",
    ]


def jrc_monthly_reference(aoi,transform,width,height,inside,out_dir,year=2024,month=12):
    # MonthlyHistory values: 0=no observation, 1=not water, 2=water.
    tiles=jrc_tile_names(aoi.bounds)
    ref=np.full((height,width),np.nan,dtype=np.float32); used=[]
    for tile in tiles:
        urls=jrc_monthly_urls(tile,year,month)
        tile_ok=False; tile_errors=[]
        for url in urls:
            for attempt in range(3):
                try:
                    with rasterio.open(url) as src:
                        temp=np.full((height,width),np.nan,dtype=np.float32)
                        reproject(source=rasterio.band(src,1),destination=temp,src_transform=src.transform,src_crs=src.crs,src_nodata=0,dst_transform=transform,dst_crs="EPSG:4326",dst_nodata=np.nan,resampling=Resampling.nearest)
                        tile_valid=inside&np.isfinite(temp)
                        valid_in_tile=int(tile_valid.sum())
                        if valid_in_tile:
                            fill=tile_valid&~np.isfinite(ref)
                            ref[fill]=temp[fill]
                            used.append({"tile":tile,"url":url,"crs":src.crs.to_string() if src.crs else None,"source_resolution":list(src.res) if src.res else None,"valid_pixels_in_tile":valid_in_tile,"valid_pixels_added":int(fill.sum())})
                            tile_ok=True
                        else:
                            tile_errors.append(f"{url}: tile opened but had zero valid monthly observations inside AOI")
                    if tile_ok:
                        break
                except Exception as exc:
                    tile_errors.append(f"{url} (attempt {attempt+1}/3): {type(exc).__name__}: {str(exc)[:180]}")
                    if attempt < 2:
                        time.sleep(min(2 ** (attempt + 1), 8))
            if tile_ok:
                break
        if not tile_ok:
            used.append({"tile":tile,"status":"no_valid_observations_from_any_mirror","errors":tile_errors})
    valid=inside&np.isin(ref,[1,2])
    if int(valid.sum())<100:
        # Preserve the failed primary as an explicit gap, but continue to acquire
        # a same-variable Sentinel-2 optical water classification backup.
        print(f"JRC monthly reference unavailable ({int(valid.sum())} valid pixels); continuing with separately reported Sentinel-2 backup.", flush=True)
    return ref,valid,used

def comparison_metrics(reference, candidate):
    ok=np.isfinite(reference)&np.isfinite(candidate)
    ref=reference[ok].astype(bool); pred=candidate[ok].astype(bool)
    n=int(ok.sum())
    if n<100: return {"status":"insufficient_overlap","overlap_pixels":n}
    tp=int((ref&pred).sum()); tn=int((~ref&~pred).sum()); fp=int((~ref&pred).sum()); fn=int((ref&~pred).sum())
    return {"status":"compared_not_ground_truth","overlap_pixels":n,"true_positive":tp,"true_negative":tn,"false_positive":fp,"false_negative":fn,"precision":round(tp/(tp+fp),4) if tp+fp else None,"recall":round(tp/(tp+fn),4) if tp+fn else None,"specificity":round(tn/(tn+fp),4) if tn+fp else None,"f1":round(2*tp/(2*tp+fp+fn),4) if 2*tp+fp+fn else None}

def landsat_ndwi(green_dn, nir_dn, qa_pixel):
    """Landsat Collection 2 Level-2 NDWI with USGS SR scaling and QA_PIXEL mask."""
    green_dn = np.asarray(green_dn, dtype=np.float32)
    nir_dn = np.asarray(nir_dn, dtype=np.float32)
    qa = np.asarray(qa_pixel)
    if green_dn.shape != nir_dn.shape or green_dn.shape != qa.shape:
        raise ValueError("Landsat green, NIR and QA_PIXEL grids must match")
    green = green_dn * 0.0000275 - 0.2
    nir = nir_dn * 0.0000275 - 0.2
    qa = np.where(np.isfinite(qa), qa, 65535).astype(np.uint16)
    clear = np.isfinite(green_dn) & np.isfinite(nir_dn)
    for bit in (0, 1, 2, 3, 4, 5):
        clear &= (qa & (1 << bit)) == 0
    denominator = green + nir
    valid = clear & np.isfinite(green) & np.isfinite(nir) & (np.abs(denominator) > 1e-4)
    ndwi = np.full(green.shape, np.nan, dtype=np.float32)
    ndwi[valid] = (green[valid] - nir[valid]) / denominator[valid]
    return ndwi, valid


def water_catalogue_endpoints(collection):
    """Choose an asset-accessible catalogue first for each collection.

    Landsat Collection 2 Level-2 assets in the Earth Search AWS bucket may
    require Requester Pays authorization, so anonymous S3 reads are not valid.
    Planetary Computer provides signed HTTPS asset URLs for this collection.
    Sentinel-2 keeps Earth Search first, with Planetary Computer as fallback.
    """
    earth_search=("Earth Search","https://earth-search.aws.element84.com/v1",False)
    planetary=("Planetary Computer",CATALOG_URL,True)
    return [planetary,earth_search] if collection=="landsat-c2-l2" else [earth_search,planetary]


def water_stac_items(collection,aoi,start,end,limit=500,query=None):
    """Retrieve matched-window optical scenes from two STAC catalogues.

    Landsat uses signed Planetary Computer assets first to avoid unsupported
    anonymous reads from Requester Pays S3. Sentinel-2 uses Earth Search first.
    Both routes preserve the same collection, variable, AOI and date window;
    no cross-variable substitution.
    """
    endpoints=water_catalogue_endpoints(collection)
    errors=[]
    for label,endpoint,needs_signing in endpoints:
        for attempt in range(3):
            try:
                client=Client.open(endpoint)
                search=client.search(collections=[collection],intersects=mapping(aoi),
                    datetime=f"{start}/{end}",limit=limit,query=query)
                items=list(search.items())
                if not items:
                    raise RuntimeError(f"{label} returned zero items for {collection}")
                items=sorted(items,key=lambda x:x.datetime or datetime.min.replace(tzinfo=timezone.utc),reverse=True)
                if needs_signing:
                    signed=[]
                    for item in items:
                        signed.append(planetary_computer.sign(item))
                    items=signed
                print(f"WATER STAC: {label} supplied {len(items)} {collection} items",flush=True)
                return items
            except Exception as exc:
                errors.append(f"{label} attempt {attempt+1}/3: {type(exc).__name__}: {str(exc)[:240]}")
                if attempt<2:
                    delay=min(30,2**(attempt+1))
                    print(f"WATER STAC RETRY: {errors[-1]}; waiting {delay}s",flush=True)
                    time.sleep(delay)
    raise RuntimeError(f"All optical STAC catalogues failed for {collection}: "+" | ".join(errors[-6:]))

def process_water_aoi(module_id,aoi,catalog):
    # Bound remote COG requests so one stalled range request cannot hold a job indefinitely.
    os.environ.setdefault("GDAL_HTTP_TIMEOUT", "60")
    os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "2")
    os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "1")
    os.environ.setdefault("CPL_VSIL_CURL_USE_HEAD", "NO")
    out=OUT/module_id; out.mkdir(parents=True,exist_ok=True)
    west,south,east,north=aoi.bounds; width,height=720,540
    transform=from_origin(west,north,(east-west)/width,(north-south)/height)
    inside=geometry_mask([mapping(aoi)],out_shape=(height,width),transform=transform,invert=True)

    # JRC is retained as a third-party reference context. Its 2024-12 tiles are
    # optional because upstream mirrors can reject remote range reads (HTTP 403).
    # It is never silently treated as a successful primary when no pixels exist.
    jrc,jrc_valid,jrc_tiles=jrc_monthly_reference(aoi,transform,width,height,inside,out)
    jrc_water=np.where(jrc_valid,(jrc==2).astype(np.float32),np.nan)
    write_cog(jrc_water,transform,out/"jrc-monthly-water-2024-12.tif",{
        "source":"JRC Global Surface Water Monthly History v1.5",
        "period":"2024-12","class_0":"no_observation","class_1":"not_water",
        "class_2":"water","measurement":"monthly_surface_water_classification",
        "role":"optional_reference_context_not_primary"
    })

    # Sentinel-2 is the primary optical NDWI classification; Landsat C2 L2 is
    # the independent same-variable backup. Both use a matched December 2024
    # observation window and retain their own COGs and QA masks.
    reference_date=datetime(2024,12,15,tzinfo=timezone.utc).date()
    start="2024-11-29"; end="2024-12-31"
    s2items=water_stac_items("sentinel-2-l2a",aoi,start,end,limit=500,query={"eo:cloud_cover":{"lt":70}})
    s1items=stac_items(catalog,"sentinel-1-rtc",aoi,start,end,limit=100)
    s2_candidates=[x for x in s2items if x.datetime and abs((x.datetime.date()-reference_date).days)<=16]
    s2_ndwi=np.full((height,width),np.nan,dtype=np.float32)
    s2_rows=[]; s2_failures=[]
    s2_candidates.sort(key=lambda x:abs((x.datetime.date()-reference_date).days))
    s2_limit=int(os.getenv("WATER_MAX_SCENES_PER_SENSOR", "120"))
    print(f"WATER {module_id}: {len(s2items)} Sentinel-2 catalogue items; {len(s2_candidates)} date-matched candidates; processing at most {s2_limit}.",flush=True)
    for scene_index,item in enumerate(s2_candidates[:s2_limit], start=1):
        try:
            si=item
            green,_,_=raster_to_grid(find_asset(si,["green","B03"]),transform,width,height,apply_scale=True)
            nir,_,_=raster_to_grid(find_asset(si,["nir","B08"]),transform,width,height,apply_scale=True)
            scl,_,_=raster_to_grid(find_asset(si,["scl","SCL"]),transform,width,height,resampling=Resampling.nearest)
            denom=green+nir
            valid=inside&np.isfinite(green)&np.isfinite(nir)&np.isfinite(scl)&np.isin(scl,[4,5,6])&(np.abs(denom)>1e-6)
            values=np.full((height,width),np.nan,dtype=np.float32)
            values[valid]=(green[valid]-nir[valid])/denom[valid]
            fill=valid&~np.isfinite(s2_ndwi)
            s2_ndwi[fill]=values[fill]
            s2_rows.append({"item_id":item.id,"date":item.datetime.isoformat(),"valid_pixels":int(valid.sum()),"mosaic_pixels_added":int(fill.sum()),"cloud_cover_pct":item.properties.get("eo:cloud_cover")})
            if scene_index == 1 or scene_index % 5 == 0:
                print(f"WATER {module_id}: Sentinel-2 scene {scene_index}/{min(len(s2_candidates),s2_limit)} complete; {int(fill.sum())} new pixels; {len(s2_failures)} failures.",flush=True)
            coverage=float(np.count_nonzero(inside & np.isfinite(s2_ndwi)) / max(1, int(inside.sum())))
            if coverage >= 0.985:
                print(f"WATER {module_id}: Sentinel-2 mosaic reached {coverage:.2%} valid AOI coverage after {len(s2_rows)} scenes; stopping redundant scene downloads.",flush=True)
                break
        except Exception as exc:
            s2_failures.append({"item_id":item.id,"error":f"{type(exc).__name__}: {str(exc)[:180]}"})
            print(f"WATER {module_id}: Sentinel-2 scene {scene_index} failed ({item.id}): {type(exc).__name__}: {str(exc)[:160]}",flush=True)
    s2_valid=inside&np.isfinite(s2_ndwi)
    s2_class=np.full((height,width),np.nan,dtype=np.float32)
    s2_class[s2_valid]=(s2_ndwi[s2_valid]>0.0).astype(np.float32)
    s2_name="sentinel2-ndwi.tif"
    if int(s2_valid.sum())>=100:
        write_cog(s2_ndwi,transform,out/s2_name,{
            "source":"Sentinel-2 L2A","source_scene_count":len(s2_rows),
            "source_scene_ids":";".join(x["item_id"] for x in s2_rows[:40]),
            "acquisition_dates":";".join(x["date"] for x in s2_rows[:80]),
            "index":"NDWI=(B03-B08)/(B03+B08)","classification_threshold":"NDWI > 0; exploratory",
            "scl_classes":"4,5,6; cloud/shadow/snow excluded",
            "mosaic_policy":"nearest-to-2024-12-15 scenes within 16 days; first valid pixel wins; stop after >=98.5% AOI coverage",
            "role":"primary_same_variable_optical_water_classification"
        })

    # Independent Landsat 8/9 Collection 2 Level-2 NDWI backup.
    landsat_items=water_stac_items("landsat-c2-l2",aoi,start,end,limit=500,query={"eo:cloud_cover":{"lt":70}})
    landsat_candidates=[x for x in landsat_items if x.datetime and abs((x.datetime.date()-reference_date).days)<=16]
    landsat_candidates.sort(key=lambda x:abs((x.datetime.date()-reference_date).days))
    landsat_ndwi_mosaic=np.full((height,width),np.nan,dtype=np.float32)
    landsat_rows=[]; landsat_failures=[]
    landsat_limit=int(os.getenv("WATER_MAX_SCENES_PER_SENSOR", "120"))
    print(f"WATER {module_id}: {len(landsat_items)} Landsat catalogue items; {len(landsat_candidates)} date-matched candidates; processing at most {landsat_limit}.",flush=True)
    for scene_index,item in enumerate(landsat_candidates[:landsat_limit], start=1):
        try:
            si=item
            green,_,_=raster_to_grid(find_asset(si,["green","SR_B3"]),transform,width,height)
            nir,_,_=raster_to_grid(find_asset(si,["nir08","SR_B5"]),transform,width,height)
            qa,_,_=raster_to_grid(find_asset(si,["qa_pixel","QA_PIXEL"]),transform,width,height,resampling=Resampling.nearest)
            values,valid_local=landsat_ndwi(green,nir,qa)
            valid=inside&valid_local
            fill=valid&~np.isfinite(landsat_ndwi_mosaic)
            landsat_ndwi_mosaic[fill]=values[fill]
            landsat_rows.append({"item_id":item.id,"date":item.datetime.isoformat(),"valid_pixels":int(valid.sum()),"mosaic_pixels_added":int(fill.sum()),"cloud_cover_pct":item.properties.get("eo:cloud_cover")})
            if scene_index == 1 or scene_index % 5 == 0:
                print(f"WATER {module_id}: Landsat scene {scene_index}/{min(len(landsat_candidates),landsat_limit)} complete; {int(fill.sum())} new pixels; {len(landsat_failures)} failures.",flush=True)
            coverage=float(np.count_nonzero(inside & np.isfinite(landsat_ndwi_mosaic)) / max(1, int(inside.sum())))
            if coverage >= 0.985:
                print(f"WATER {module_id}: Landsat mosaic reached {coverage:.2%} valid AOI coverage after {len(landsat_rows)} scenes; stopping redundant scene downloads.",flush=True)
                break
        except Exception as exc:
            landsat_failures.append({"item_id":item.id,"error":f"{type(exc).__name__}: {str(exc)[:180]}"})
            print(f"WATER {module_id}: Landsat scene {scene_index} failed ({item.id}): {type(exc).__name__}: {str(exc)[:160]}",flush=True)
    landsat_valid=inside&np.isfinite(landsat_ndwi_mosaic)
    landsat_class=np.full((height,width),np.nan,dtype=np.float32)
    landsat_class[landsat_valid]=(landsat_ndwi_mosaic[landsat_valid]>0.0).astype(np.float32)
    cross_sensor=comparison_metrics(s2_class,landsat_class)
    backup_rows=[]
    if int(landsat_valid.sum())>=100:
        landsat_name="landsat-c2-ndwi.tif"
        write_cog(landsat_ndwi_mosaic,transform,out/landsat_name,{
            "source":"Landsat 8/9 Collection 2 Level-2","scene_count":len(landsat_rows),
            "scene_ids":";".join(x["item_id"] for x in landsat_rows[:40]),
            "acquisition_dates":";".join(x["date"] for x in landsat_rows[:80]),
            "index":"NDWI=(SR_B3-SR_B5)/(SR_B3+SR_B5)",
            "reflectance_scale":"DN * 0.0000275 - 0.2",
            "qa":"QA_PIXEL bits 0-5 masked",
            "classification_threshold":"NDWI > 0; exploratory",
            "mosaic_policy":"nearest-to-2024-12-15 scenes within 16 days; first valid pixel wins; stop after >=98.5% AOI coverage",
            "role":"independent_same_variable_backup"
        })
        backup_rows.append({
            "source_id":"LANDSAT_C2_L2_NDWI","status":"processed",
            "scene_count":len(landsat_rows),"catalogue_candidates":len(landsat_candidates),"candidate_limit":landsat_limit,"candidate_limit_reached":len(landsat_candidates)>landsat_limit,"scene_ids":[x["item_id"] for x in landsat_rows],
            "acquisition_dates":[x["date"] for x in landsat_rows],
            "valid_pixels":int(landsat_valid.sum()),
            "valid_fraction":round(float(landsat_valid.sum()/inside.sum()),4),
            "water_pixels":int(np.nansum(landsat_class==1)),
            "water_comparison":cross_sensor,"failures":landsat_failures[:30],
            "cog":landsat_name
        })
    else:
        backup_rows.append({"source_id":"LANDSAT_C2_L2_NDWI","status":"insufficient_mosaic_coverage",
            "scene_count":len(landsat_rows),"valid_pixels":int(landsat_valid.sum()),
            "failures":landsat_failures[:30]})

    # Sentinel-1 is contextual SAR backscatter only, never converted into a
    # water class. A transient signed-asset HTTP error must not discard the
    # valid optical products above.
    if s1items:
        try:
            item=min(s1items,key=lambda x:abs((x.datetime.date()-reference_date).days) if x.datetime else 9999)
            si=planetary_computer.sign(item)
            vv,_,_=raster_to_grid(find_asset(si,["vv","VV"]),transform,width,height)
            vv_valid=inside&np.isfinite(vv)&(vv>0)
            if int(vv_valid.sum())>=100:
                db=np.full((height,width),np.nan,dtype=np.float32); db[vv_valid]=10*np.log10(vv[vv_valid])
                name="sentinel1-vv-db.tif"
                write_cog(db,transform,out/name,{"source":"Sentinel-1 RTC","item_id":item.id,
                    "acquired":item.datetime.isoformat() if item.datetime else "undated",
                    "measurement":"VV backscatter dB","interpretation":"context only; not a water classification"})
                backup_rows.append({"source_id":"SENTINEL1_RTC_CONTEXT","status":"processed_context_only",
                    "item_id":item.id,"date":item.datetime.isoformat() if item.datetime else None,
                    "valid_fraction":round(float(vv_valid.sum()/inside.sum()),4),"cog":name})
            else:
                backup_rows.append({"source_id":"SENTINEL1_RTC_CONTEXT","status":"insufficient_context_coverage",
                    "item_id":item.id,"valid_pixels":int(vv_valid.sum())})
        except Exception as exc:
            backup_rows.append({"source_id":"SENTINEL1_RTC_CONTEXT","status":"unavailable_optional_context",
                "error":f"{type(exc).__name__}: {str(exc)[:220]}"})
    else:
        backup_rows.append({"source_id":"SENTINEL1_RTC_CONTEXT","status":"no_scene_in_comparison_window"})

    report={
        "schema_version":"1.1.0","module_id":module_id,"generated_at":NOW.isoformat(),
        "aoi_bounds":[west,south,east,north],
        "primary":{"id":"SENTINEL2_L2A_NDWI","period":"2024-11-29/2024-12-31",
            "reference_date":"2024-12-15","valid_pixels":int(s2_valid.sum()),
            "water_pixels":int(np.nansum(s2_class==1)),"scene_count":len(s2_rows),
            "scene_ids":[x["item_id"] for x in s2_rows],"acquisition_dates":[x["date"] for x in s2_rows],
            "valid_fraction":round(float(s2_valid.sum()/inside.sum()),4),"catalogue_candidates":len(s2_candidates),"candidate_limit":s2_limit,"candidate_limit_reached":len(s2_candidates)>s2_limit,"cog":s2_name if int(s2_valid.sum())>=100 else None,
            "failures":s2_failures[:30]},
        "backups":backup_rows,
        "optional_reference":{"id":"JRC_GSW_MONTHLY_V1_5","period":"2024-12",
            "valid_pixels":int(jrc_valid.sum()),"water_pixels":int(((jrc==2)&jrc_valid).sum()),
            "tiles":jrc_tiles,"cog":"jrc-monthly-water-2024-12.tif",
            "status":"available" if int(jrc_valid.sum())>=100 else "unavailable_or_zero_observation_pixels"},
        "comparison":{"id":"SENTINEL2_L2A_NDWI_vs_LANDSAT_C2_L2_NDWI",
            "status":cross_sensor.get("status"),"metrics":cross_sensor,
            "policy":"Same NDWI definition and matched acquisition window; different optical sensor/platform. Screening comparison, not ground truth."},
        "comparison_policy":"Sentinel-2 NDWI is primary; Landsat C2 L2 NDWI is the independent same-variable backup. JRC monthly surface-water classification is optional reference context and is not required for the optical cross-sensor QA gate. Sentinel-1 VV remains separate contextual backscatter. No cross-variable substitution or averaging.",
        "limitations":["JRC Monthly History v1.5 2022-2024 is a Landsat-derived monthly classification; it may be unavailable from public tile mirrors and is not silently replaced.",
            "Sentinel-2 and Landsat NDWI are exploratory optical classifications; thresholds are not ground-truth labels.",
            "Sentinel-2 and Landsat have different spatial resolutions, overpass times, and atmospheric/BRDF effects; matched-date comparison is screening only.",
            "Sentinel-1 VV backscatter is not itself a water classification.",
            "A single month/acquisition window is a snapshot and does not establish long-term water trends."]
    }
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    if int(s2_valid.sum())<100:
        print("WATER DIAGNOSTIC",json.dumps({"module":module_id,"s2_items":len(s2items),"s2_candidates":len(s2_candidates),"s2_candidate_dates":[x.datetime.isoformat() for x in s2_candidates[:30]],"s2_processed":len(s2_rows),"s2_failures":s2_failures[:12],"landsat_items":len(landsat_items),"landsat_candidates":len(landsat_candidates),"landsat_candidate_dates":[x.datetime.isoformat() for x in landsat_candidates[:30]],"landsat_processed":len(landsat_rows),"landsat_failures":landsat_failures[:12]},ensure_ascii=False),flush=True)
        raise RuntimeError(f"{module_id}: Sentinel-2 primary NDWI has insufficient valid pixels ({int(s2_valid.sum())})")
    if int(landsat_valid.sum())<100:
        raise RuntimeError(f"{module_id}: Landsat same-variable NDWI backup has insufficient valid pixels ({int(landsat_valid.sum())})")
    if cross_sensor.get("status")!="compared_not_ground_truth":
        raise RuntimeError(f"{module_id}: Sentinel-2/Landsat NDWI comparison has insufficient overlap")
    return report

def process_water_and_caspian(boundary):
    catalog=get_catalog()
    water=process_water_aoi("water",boundary,catalog)
    # Caspian-facing national coast envelope, clipped to the official national polygon.
    coast_box=box(52.0,35.0,56.8,42.5)
    coast=boundary.intersection(coast_box)
    if coast.is_empty: raise RuntimeError("Caspian coast AOI does not intersect Turkmenistan boundary")
    caspian=process_water_aoi("caspian-coast",coast,catalog)
    print("WATER",json.dumps(water["backups"]))
    print("CASPIAN",json.dumps(caspian["backups"]))
    return water,caspian

def process_geology(boundary):
    out=OUT/"geology"; out.mkdir(parents=True,exist_ok=True)
    # World Bank's Central Asia fault selection is derived from AFEAD and explicitly
    # covers Turkmenistan; it is compared with the GEM global fault compilation.
    afe_url="https://datacatalogfiles.worldbank.org/ddh-published/0064168/2/DR0090885/AFEAD_CA_OQ_Format_%5BTYPE%5D.zip"
    afe_zip=download(afe_url,out/"afead-central-asia-openquake.zip",100000)
    afe_dir=extract_zip(afe_zip,out/"afead-source")
    afe_files=[p for p in (list(Path(afe_dir).rglob("*.geojson"))+list(Path(afe_dir).rglob("*.json"))+list(Path(afe_dir).rglob("*.shp"))+list(Path(afe_dir).rglob("*.gpkg"))) if not p.name.startswith("._") and "__MACOSX" not in p.parts]
    afe_rows=[]
    for path in afe_files:
        try:
            g=clipped_gdf(path,boundary)
            if len(g): afe_rows.append(g)
        except Exception as exc:
            print(f"AFEAD VECTOR SKIP {path.name}: {type(exc).__name__}: {str(exc)[:160]}")
    afe=gpd.GeoDataFrame(pd_concat(afe_rows),crs="EPSG:4326") if afe_rows else gpd.GeoDataFrame(geometry=[],crs="EPSG:4326")
    if len(afe): save_vector(afe,out/"afead-active-faults-turkmenistan.geojson")
    # GEM is the current primary source; download its current repository snapshot.
    gem_zip=download("https://github.com/GEMScienceTools/gem-global-active-faults/archive/refs/heads/master.zip",out/"gem-global-active-faults-master.zip",100000)
    gem_dir=extract_zip(gem_zip,out/"gem-source")
    gem_files=[p for p in (list(Path(gem_dir).rglob("*.geojson"))+list(Path(gem_dir).rglob("*.json"))+list(Path(gem_dir).rglob("*.shp"))+list(Path(gem_dir).rglob("*.gpkg"))) if not p.name.startswith("._") and "__MACOSX" not in p.parts]
    gem_rows=[]
    for path in gem_files:
        try:
            g=clipped_gdf(path,boundary)
            if len(g): gem_rows.append(g)
        except Exception as exc:
            print(f"GEM VECTOR SKIP {path.name}: {type(exc).__name__}: {str(exc)[:160]}")
    gem=gpd.GeoDataFrame(pd_concat(gem_rows),crs="EPSG:4326") if gem_rows else gpd.GeoDataFrame(geometry=[],crs="EPSG:4326")
    if len(gem): save_vector(gem,out/"gem-active-faults-turkmenistan.geojson")
    comparison=vector_overlap_metrics(gem,afe,1000) if len(gem) and len(afe) else {"status":"no_comparable_coverage","primary_features":len(gem),"backup_features":len(afe)}
    report={"schema_version":"1.0.0","module_id":"geology","generated_at":NOW.isoformat(),
      "primary":{"id":"GEM_ACTIVE_FAULTS","provider":"Global Earthquake Model","source_archive":"GEMScienceTools/gem-global-active-faults master"},
      "backup":{"id":"AFEAD_CENTRAL_ASIA","provider":"AFEAD / World Bank SFRARR","source_url":afe_url,"geographic_coverage":"Kazakhstan, Kyrgyzstan, Tajikistan, Turkmenistan, Uzbekistan plus 300 km buffer"},
      "primary_features_intersecting_turkmenistan":len(gem),"backup_features_intersecting_turkmenistan":len(afe),
      "comparison":comparison,"status":"independent_backup_processed" if len(afe)>0 else "no_comparable_backup_coverage",
      "limitations":["AFEAD is a separate regional compilation but shares some underlying published fault sources with GEM; overlap is not fully independent ground truth.","The World Bank OpenQuake export is a selected subset of AFEAD and is not the full Eurasian database.","Different fault segmentation, mapping scales, confidence classes and inclusion criteria prevent interpreting line-length differences as accuracy scores.","Absence of a mapped trace does not establish absence of an active fault."]}
    (out/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    if not len(afe): raise RuntimeError("AFEAD Central Asia export contains no active-fault features intersecting Turkmenistan")
    print("GEOLOGY",json.dumps({"primary":len(gem),"backup":len(afe),"comparison":comparison}))
    return report

def pd_concat(rows):
    import pandas as pd
    return pd.concat(rows,ignore_index=True)

def cached_module_report(folder, module_id):
    """Return a prior successful module report only when its outputs still exist."""
    folder = Path(folder)
    report_path = folder / "report.json"
    if (folder / "failure.json").exists() or not report_path.is_file():
        return None
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if report.get("module_id") != module_id or report.get("status") in {"failed", "processing_failed"}:
        return None
    outputs = report.get("outputs")
    if isinstance(outputs, list) and outputs:
        for name in outputs:
            rel = Path(str(name))
            if rel.is_absolute() or ".." in rel.parts:
                return None
            target = folder / rel
            if not target.is_file() or target.stat().st_size == 0:
                return None
    else:
        products = [p for p in folder.rglob("*") if p.is_file() and p.name not in {"report.json", "failure.json"}]
        if not products or any(p.stat().st_size == 0 for p in products):
            return None
    return report


def main():
    boundary=load_boundary()
    OUT.mkdir(parents=True,exist_ok=True)
    tasks=[
        ("rivers",lambda:process_rivers(boundary)),
        ("topography",lambda:process_topography(boundary)),
        ("land-cover",lambda:process_landcover(boundary)),
        ("geology",lambda:process_geology(boundary)),
        ("water",lambda:process_water_aoi("water",boundary,get_catalog())),
        ("caspian-coast",lambda:process_water_aoi("caspian-coast",boundary.intersection(box(52.0,35.0,56.8,42.5)),get_catalog())),
    ]
    requested = [x.strip() for x in os.getenv("MODULES", "").split(",") if x.strip()]
    if requested:
        known = {module_id for module_id, _ in tasks}
        unknown = sorted(set(requested) - known)
        if unknown:
            raise RuntimeError(f"Unknown MODULES entries: {unknown}; valid modules: {sorted(known)}")
        tasks = [(module_id, task) for module_id, task in tasks if module_id in set(requested)]
    reports={}; failures={}
    print("GEOGRAPHY MODULE BATCH", json.dumps({"selected": [x for x, _ in tasks]}, ensure_ascii=False), flush=True)
    for module_id,task in tasks:
        folder=OUT/module_id
        cached=cached_module_report(folder,module_id)
        if cached is not None:
            reports[module_id]=cached
            print(f"CHECKPOINT RESTORED {module_id}: successful outputs reused; processing skipped.",flush=True)
            continue
        try:
            reports[module_id]=task()
            (folder/"failure.json").unlink(missing_ok=True)
        except Exception as exc:
            message=f"{type(exc).__name__}: {str(exc)[:700]}"
            failures[module_id]=message
            folder.mkdir(parents=True,exist_ok=True)
            failed={"schema_version":"1.0.0","module_id":module_id,"generated_at":NOW.isoformat(),"status":"processing_failed","error":message,"diagnostic_report_preserved":(folder/"report.json").exists(),"no_silent_substitution":True}
            (folder/"failure.json").write_text(json.dumps(failed,indent=2,ensure_ascii=False)+"\n")
            print(f"MODULE FAILED {module_id}: {message}")
    summary={"schema_version":"1.1.0","generated_at":NOW.isoformat(),
      "modules":{k:("processed_review_pending" if k in reports else "processing_failed") for k,_ in tasks},
      "failures":failures,"no_silent_substitution":True,
      "reports":{k:f"{k}/report.json" for k,_ in tasks}}
    (OUT/"remaining-modules-summary.json").write_text(json.dumps(summary,indent=2,ensure_ascii=False)+"\n")
    print("REMAINING MODULE SUMMARY",json.dumps(summary,ensure_ascii=False))


if __name__=="__main__":
    main()
