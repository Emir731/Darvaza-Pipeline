# Landsat optical and surface-temperature products

## Scope

The current processing stage uses Landsat 8/9 Collection 2 Level-2 scenes intersecting the Darvaza area of interest. It creates clipped Cloud Optimized GeoTIFFs (COGs) and PNG previews for three optical indices and, when the required assets are present and pass quality screening, land-surface temperature (LST).

This stage is exploratory. It does **not** perform crater-boundary segmentation, estimate flame/core temperature, establish temporal surface change, or claim independent scientific validation.

## Products

| Product | Formula / source | Interpretation |
|---|---|---|
| NDVI | (NIR - Red) / (NIR + Red) | Vegetation spectral context |
| NDMI | (NIR - SWIR1) / (NIR + SWIR1) | Vegetation/surface moisture context |
| MNDWI | (Green - SWIR1) / (Green + SWIR1) | Water-index context; not crater segmentation |
| LST | Landsat ST_B10 (Planetary Computer asset lwir11) scaled to Kelvin, then converted to °C | Satellite land-surface temperature, not flame or crater-core temperature |

Landsat Collection 2 Level-2 surface-reflectance bands use DN × 0.0000275 - 0.2. The surface-temperature band uses DN × 0.00341802 + 149.0 Kelvin. The Planetary Computer exposes the thermal uncertainty band as qa (ST_QA), scaled by 0.01 K per DN.

## Quality screening

- QA_PIXEL bits 0-5 are excluded: fill, dilated cloud, cirrus, cloud, cloud shadow, and snow.
- Optical index calculations require aligned clipped arrays, finite reflectance values, and a stable normalized-difference denominator.
- LST requires a non-fill thermal value and ST_QA uncertainty no greater than 5 K, in addition to QA_PIXEL screening.
- A scene/product with fewer than 20% valid AOI pixels is skipped rather than presented as a result.
- The 5 K uncertainty cutoff and 20% valid-pixel minimum are project screening choices, not official USGS quality classes.

## Resolution and interpretation limits

The output rasters use the scene's projected grid. The Landsat thermal instrument has coarser native spatial resolution than the 30 m output grid; the delivered surface-temperature layer is resampled to the product grid. A 30 m grid cell therefore does not mean the thermal instrument independently resolved a 30 m feature. The Darvaza fire is smaller than a typical thermal pixel, so mixed-pixel effects are substantial.

LST is the temperature of the observed land surface under the Level-2 retrieval assumptions. It must never be labelled as flame temperature, gas temperature, or crater-core temperature. Hotspot point detections from VIIRS/MODIS are a separate data product and are not converted into crater temperature.

The configured AOI is an approximate bounding box. It is not a surveyed crater outline. The indices in this stage are not used to infer crater area or boundary displacement.

## Reproducibility

Each processing report records scene IDs, acquisition timestamps, cloud cover, valid-pixel percentages, product filenames, and failures. Each COG stores its product name, units, source scene ID, QA mask description, and exploratory status in GeoTIFF tags.

The workflow runs five independent end-to-end verification passes. Each pass repeats the offline unit test suite five times, processes real catalogue scenes, validates every generated COG and preview, and uploads an artifact. The public manifest is updated only after all five passes succeed.

## Next stages

1. Add Sentinel-2 10 m optical processing for higher-detail visual inspection.
2. Add Sentinel-1 RTC/backscatter processing with terrain and speckle controls.
3. Develop a separately validated crater-boundary segmentation method.
4. Co-register multi-date products before any surface-change calculation.
5. Add independent validation and uncertainty reporting before publishing scientific claims.
