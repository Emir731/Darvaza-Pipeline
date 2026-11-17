# Darvaza Watch — Competition project brief

## One-sentence pitch

Darvaza Watch turns public satellite observations into an accessible, reproducible monitoring dashboard for the Darvaza Gas Crater, while clearly separating observed signals from scientific conclusions.

## The problem

The Darvaza crater is a small, persistent thermal feature in a remote region. Satellite data is distributed across multiple missions and products, each with different spatial resolution, acquisition timing and quality limitations. A single map or a single hotspot record can be misleading without context.

## The solution

Darvaza Watch automatically discovers and processes:
- Landsat 8/9 Collection 2 Level-2 optical and surface-temperature products.
- Sentinel-2 Level-2A surface reflectance.
- Sentinel-1 RTC radar backscatter.
- NASA FIRMS VIIRS and MODIS active-fire / thermal-anomaly detections.

The dashboard presents the observations, processed image layers, daily fire-feed checks, comparison maps, data-quality warnings and validation status in one place.

## What is technically distinctive

1. **One study-area geometry:** every raster product is clipped to the project polygon, and the dashboard shows the same polygon on the map and 3D globe.
2. **Honest missing-data handling:** cloudy scenes, unavailable bands, feed failures and checked-zero detections are separate states.
3. **Multi-sensor context:** optical indices, radar backscatter, thermal retrievals and coarse hotspot products are not treated as interchangeable measurements.
4. **Reproducible processing:** source scene IDs, acquisition dates, processing version, raster products, warnings and test results are published.
5. **Accessible public interface:** a desktop and mobile dashboard makes the data understandable without requiring users to open GIS software.
6. **Scientific guardrails:** comparison products are restricted to compatible sensor/product/geometry groups and remain labelled exploratory until independent validation is completed.

## Current demonstrated outputs

The latest verified automated run on 17 November 2026 discovered 113 observations, processed 12 scenes into 16 raster products, completed 20 unit tests, recorded five daily checks for each of four FIRMS feeds, and published the manifest and data to the public data repository.

The same run reported six skipped-product warnings. Diagnostics showed 100% source-data coverage but 0% clear pixels for those scenes, consistent with the QA masks rejecting the full AOI because of scene conditions. Those products were skipped rather than fabricated.

The run did not yet produce a change map. A later code update now carries comparison-group metadata into product records and calculates descriptive change statistics; that change must pass a new end-to-end run before it can be presented as demonstrated output.

## What the results do and do not mean

- A scene catalogue record means a satellite collected data in the broader area; it does not guarantee that the crater is clear or resolved.
- A zero FIRMS count means no matching detection point was returned in the checked request window and polygon. It does not prove that no heat source exists.
- Landsat ST_B10 estimates land-surface temperature. It is not flame temperature or a direct crater-core measurement.
- Resampling a thermal image to a smaller pixel grid does not increase its physical thermal resolution.
- A raster difference is an exploratory image comparison, not proof of physical environmental change.

## Validation still needed

The current AOI polygon is user-supplied and visually reviewable, but not survey-grade. Temperature has no in-situ, time-matched reference. Change analysis needs sub-pixel co-registration, a stable-target noise estimate and independent reference checks. These limitations are documented in the [Scientific validation protocol](SCIENTIFIC_VALIDATION.md).

## Live demonstration

- Website: https://emir731.github.io/Darvaza-Data/
- Pipeline: https://github.com/Emir731/Darvaza-Pipeline/tree/feature/darvaza-nisar-observatory
- Public data: https://github.com/Emir731/Darvaza-Data/tree/feature/darvaza-3d-observatory
- Latest verified pipeline run: https://github.com/Emir731/Darvaza-Pipeline/actions/runs/44135472972

## Suggested 90-second demonstration

1. Start with the live dashboard and point out the study polygon.
2. Open the satellite catalogue and show that a discovered scene is not automatically a usable image.
3. Open one Sentinel-2 or Landsat product and explain its spatial resolution and valid-pixel percentage.
4. Open the FIRMS section and show the separate feed checks and five-day daily history.
5. Open data quality and explain why cloudy observations are skipped.
6. Finish with the scientific validation protocol and explain the next field/reference-data steps.

## Responsible next milestone

The next major scientific milestone is not adding more colourful maps. It is obtaining documented reference observations, validating the AOI boundary, measuring co-registration residuals and testing change products against independent evidence.
