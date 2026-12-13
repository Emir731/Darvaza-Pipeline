#!/usr/bin/env python3
"""Build season-matched MODIS NDVI samples for five Turkmenistan city windows.

This is a point-window reference series, not a national desertification map.
MOD13Q1 QA bit fields are decoded; good MODLAND quality and high/near-high usefulness are retained.
"""
from __future__ import annotations
import json, statistics, sys, time
from datetime import datetime, timezone
from pathlib import Path
import requests

API = "https://modis.ornl.gov/rst/api/v1"
PRODUCT = "MOD13Q1"
START_YEAR, END_YEAR, TARGET_DOY, MAX_DATE_OFFSET = 2016, 2025, 196, 24
SAMPLE_HALF_WIDTH_KM = 2
MIN_VALID_YEARS_PER_SITE = 8
SITES = {
    "Ashgabat": (37.9601, 58.3261),
    "Turkmenbashi": (40.0222, 52.9552),
    "Dashoguz": (41.8363, 59.9666),
    "Mary": (37.6000, 61.8333),
    "Turkmenabat": (39.0733, 63.5786),
}

def select_annual_dates(dates, start_year=START_YEAR, end_year=END_YEAR):
    grouped = {}
    for item in dates:
        modis_date, calendar_date = str(item.get("modis_date", "")), str(item.get("calendar_date", ""))
        try:
            year, doy = int(calendar_date[:4]), int(modis_date[-3:])
        except (TypeError, ValueError):
            continue
        if start_year <= year <= end_year:
            grouped.setdefault(year, []).append((abs(doy-TARGET_DOY), modis_date, calendar_date))
    selected = []
    for year in range(start_year, end_year+1):
        options = grouped.get(year, [])
        if options:
            offset, modis_date, calendar_date = min(options)
            if offset <= MAX_DATE_OFFSET:
                selected.append({"year":year,"modis_date":modis_date,"calendar_date":calendar_date,
                                 "target_day_of_year":TARGET_DOY,"offset_days":offset})
    return selected

def has_sufficient_valid_years(samples, minimum=MIN_VALID_YEARS_PER_SITE):
    return sum(sample.get("valid_pixel_count", 0) > 0 for sample in samples) >= minimum

def modis_quality_is_acceptable(raw_flag):
    """Decode the 16-bit MOD13Q1 VI_Quality word.

    Bits 0–1 are MODLAND QA (00 = good); bits 2–5 are VI usefulness
    (0 = highest, 1 = next-highest). Comparing the entire word to zero
    incorrectly rejects otherwise good pixels with non-zero ancillary flags.
    """
    try:
        flag = int(raw_flag) & 0xFFFF
    except (TypeError, ValueError):
        return False
    modland_quality = flag & 0b11
    vi_usefulness = (flag >> 2) & 0b1111
    return modland_quality == 0 and vi_usefulness <= 1


def summarize_subset(payload):
    bands = {str(item.get("band")):item.get("data",[]) for item in payload.get("subset",[])}
    ndvi, qa = bands.get("250m_16_days_NDVI"), bands.get("250m_16_days_VI_Quality")
    if not isinstance(ndvi,list) or not isinstance(qa,list):
        raise ValueError("MOD13Q1 NDVI and VI-quality bands are missing")
    if len(ndvi) != len(qa):
        raise ValueError("MOD13Q1 NDVI and VI-quality bands have different lengths")
    values=[]
    good_qa_count = 0
    for raw, quality in zip(ndvi,qa):
        try: value = int(raw)
        except (TypeError,ValueError): continue
        if not modis_quality_is_acceptable(quality):
            continue
        good_qa_count += 1
        if -2000 <= value <= 10000:
            values.append(value*0.0001)
    quality_rule = "MODLAND QA bits 0–1 = 00 (good); VI usefulness bits 2–5 = 0 or 1; NDVI scaled by 0.0001"
    if not values:
        return {"mean_ndvi":None,"median_ndvi":None,"valid_pixel_count":0,
                "good_qa_pixel_count":good_qa_count,"total_pixel_count":len(ndvi),
                "quality_rule":quality_rule}
    return {"mean_ndvi":round(statistics.fmean(values),4),
            "median_ndvi":round(statistics.median(values),4),
            "valid_pixel_count":len(values),"good_qa_pixel_count":good_qa_count,
            "total_pixel_count":len(ndvi),"quality_rule":quality_rule}

def get_json(session,path,params,retries=5):
    last=None
    for attempt in range(retries):
        try:
            response=session.get(f"{API}/{path}",params=params,timeout=(30,90))
            response.raise_for_status()
            return response.json()
        except (requests.RequestException,ValueError) as exc:
            last=exc
            if attempt+1<retries: time.sleep(min(2**(attempt+1),16))
    raise RuntimeError(f"ORNL MODIS API failed for {path}: {last}")

def build(session=None):
    session=session or requests.Session()
    session.headers.update({"Accept":"application/json","User-Agent":"DarvazaWatch/1.0 geography research"})
    result={
      "schema_version":"1.0.0","product":PRODUCT,
      "product_title":"MODIS/Terra Vegetation Indices 16-Day L3 Global 250 m V061",
      "provider":"NASA LP DAAC / ORNL DAAC TESViS","spatial_resolution_m":250,
      "composite_frequency_days":16,"period":f"{START_YEAR}-{END_YEAR}",
      "sampling_method":"For each year, select the available 16-day composite nearest day 196 (mid-July), within 24 days; summarize the approximately 4 km × 4 km ORNL subset around each fixed city coordinate.",
      "quality_method":"Decode the 16-bit MOD13Q1 250m_16_days_VI_Quality word: retain MODLAND QA bits 0–1 = 00 (good) and VI usefulness bits 2–5 = 0 or 1; scale integer NDVI by 0.0001 and exclude fill/out-of-range values.",
      "interpretation":"Five fixed city-centred sample windows only. This is not a country-wide area-weighted NDVI trend and cannot diagnose desertification by itself.",
      "limitations":[
        "The five city windows are illustrative reference locations, not a representative national sample.",
        "A single mid-July composite per year does not capture full seasonal vegetation dynamics.",
        "NDVI responds to vegetation, soil background, irrigation, rainfall and management; it is not a direct desertification measurement.",
        "Good MODLAND QA and the two highest VI-usefulness classes are retained; remaining aerosol, view-angle and land-cover effects still require interpretation.",
        "No independent field validation or national pixel-wise trend raster is provided."
      ],
      "retrieved_at":datetime.now(timezone.utc).isoformat().replace("+00:00","Z"),"sites":[]}
    for name,(lat,lon) in SITES.items():
        dates=get_json(session,f"{PRODUCT}/dates",{"latitude":lat,"longitude":lon})
        selected=select_annual_dates(dates.get("dates",[]))
        samples=[]
        for date in selected:
            payload=get_json(session,f"{PRODUCT}/subset",{
                "latitude":lat,"longitude":lon,"startDate":date["modis_date"],"endDate":date["modis_date"],
                "kmAboveBelow":SAMPLE_HALF_WIDTH_KM,"kmLeftRight":SAMPLE_HALF_WIDTH_KM})
            samples.append({**date,**summarize_subset(payload)})
            time.sleep(0.15)
        valid_year_count=sum(x["valid_pixel_count"]>0 for x in samples)
        valid_pixels=sum(x["valid_pixel_count"] for x in samples)
        print(f"{name}: {len(dates.get('dates', []))} available composites; {len(selected)} season-matched samples; {valid_year_count} valid site-years; {valid_pixels} accepted pixels", flush=True)
        result["sites"].append({"name":name,"latitude":lat,"longitude":lon,
            "window_km_above_below":SAMPLE_HALF_WIDTH_KM,"window_km_left_right":SAMPLE_HALF_WIDTH_KM,"samples":samples,
            "valid_year_count":valid_year_count,"valid_pixel_count":valid_pixels})
    if len(result["sites"])!=5: raise RuntimeError("Expected exactly five fixed city sample windows")
    insufficient=[site["name"] for site in result["sites"]
                  if site["valid_year_count"] < MIN_VALID_YEARS_PER_SITE]
    if insufficient:
        details=[f"{site['name']}={site['valid_year_count']}/{END_YEAR-START_YEAR+1}"
                 for site in result["sites"] if site["name"] in insufficient]
        raise RuntimeError(
            f"Each city must have at least {MIN_VALID_YEARS_PER_SITE} quality-approved years; "
            + ", ".join(details)
        )
    return result

def main():
    output=Path(sys.argv[1] if len(sys.argv)>1 else "geography/assets/modis-vegetation-samples.json")
    output.parent.mkdir(parents=True,exist_ok=True)
    data=build()
    tmp=output.with_suffix(output.suffix+".tmp")
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    tmp.replace(output)
    count=sum(site["valid_year_count"] for site in data["sites"])
    print(f"MODIS season-matched vegetation samples: {len(data['sites'])} sites; {count} valid site-years")
    print(f"Output: {output} ({output.stat().st_size} bytes)")

if __name__=="__main__": main()
