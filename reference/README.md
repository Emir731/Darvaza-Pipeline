# Darvaza crater boundary: candidate segmentation and independent reference protocol

## What this pipeline can publish

The Sentinel-2 L2A workflow creates **candidate masks**, polygons and previews. It runs multiple spectral-feature / Otsu-threshold variants, constrains connected components to a search region around the configured approximate centre, and reports the area sensitivity of the resulting candidates.

This is an exploratory extraction, not a verified crater rim. The configured centre and search radius are provisional. A candidate can be wrong even when code and raster QA pass.

The workflow resamples the 20 m B11 and SCL bands to the 10 m B04/B08 output grid. That is a common grid, not new 10 m SWIR information. Sentinel-2 has no thermal band; no flame or crater-core temperature is inferred.

## Area and uncertainty

The pipeline reports candidate-mask areas and their min / median / max / standard deviation across algorithm variants. These values describe **algorithmic sensitivity only**. They are not a confidence interval, and must not be described as the true crater area.

After an independent reference polygon is supplied, the validator reports:
- IoU and Dice overlap
- precision and recall
- boundary F1 within a 20 m tolerance
- reference polygon area, candidate area, signed area bias and relative absolute area error

The validator evaluates the precomputed consensus mask (not the best-scoring threshold variant) to avoid selecting a model against the validation reference. It reports symmetric Hausdorff distance and an approximate 95% positional area envelope from the recorded error terms. The operational thresholds in the validation report are starting criteria, not universal scientific standards. A geomorphology / remote-sensing expert must approve or pre-register thresholds before formal claims.

## Required independent reference

Provide these two files:

1. `reference/crater-boundary.geojson`: a valid polygon or multipolygon in the CRS specified in the metadata (prefer RFC 7946 EPSG:4326).
2. `reference/reference-metadata.json`: copy the template and fill every field.

Minimum reference requirements:
- Orthorectified, georeferenced high-resolution imagery at 5 m or finer (preferably 1 m or finer for this small feature).
- Acquisition date close to the satellite scene used for comparison; record the actual date.
- A clearly defined geomorphic boundary (for example, the outer physical rim / break-in-slope), not the visible flame, smoke, bright thermal core or a rectangular AOI.
- One annotator and a different independent reviewer; reviewer sign-off is required.
- Reference must be drawn without seeing the model candidate masks and must not be derived from this pipeline.
- Record provider, item ID / URL, license, CRS, pixel size, annotation protocol and review date.
- Record 1-sigma horizontal geolocation accuracy, annotation uncertainty and measured co-registration RMSE; the validator combines these as independent Gaussian errors and reports an approximate 95% positional area envelope.
- Keep ambiguous or obscured sections documented. If the rim is not observable, mark it as uncertain rather than guessing.

A public satellite catalogue scene, a thumbnail, or a second run of the same algorithm is not an independent reference.

## Independent validation status

If the reference files are absent or metadata are incomplete, the pipeline writes a pending report and does not claim independent validation. Synthetic unit-test polygons test the metric code only; they are not scientific evidence about Darvaza.

## Reproducibility

The workflow runs five independent CI passes, saves each pass as an artifact, checks masks and provenance, and publishes only the exploratory candidates and explicit validation status. Once a real reference is supplied, rerun the workflow to compute the independent metrics.
