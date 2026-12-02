# National geography catalogue publication

The national geography catalogue is maintained in the public Darvaza-Data repository at geography/catalog.json and mirrored to the Hugging Face dataset at drake31/darvaza-watch-data.

The publisher validates all 12 module identifiers, each dataset's provider, resolution, source URL, licence and limitations. It uploads the new manifest and catalogue before pruning assets that are no longer referenced. If a referenced asset is absent locally but already exists in the dataset, it is retained; if it is missing from both locations, publication fails safely.

The catalogue is a provenance register, not proof that all analytical layers have been computed. Modules remain planned or partial until their actual data products are published and checked. The website reads the catalogue from Hugging Face first, with the public GitHub copy as a fallback if the dataset copy is not yet available.

Large source scenes are not copied into Git. Derived products should be cropped to the national area of interest, use Cloud Optimized GeoTIFFs and overviews where appropriate, and share common inputs such as the elevation model. The project does not enforce an arbitrary 20 GB ceiling; storage should be measured and optimized against real product requirements.


## Publication runtime

The publishing workflow installs both `huggingface_hub` and `requests`, then builds the OSM waterways extract before validating and uploading the national catalogue. The waterways builder retries up to six times across the configured Overpass endpoints. The workflow timeout is sized to allow that retry policy to complete. A GeoJSON layer may reference either a validated local asset path or a traceable HTTPS GeoJSON source; local assets are still checked for safe paths and existence.


## Post-publication verification

A successful GitHub Actions job is necessary but not sufficient evidence that the public mirror is readable. After each publication, verify the following paths directly in the target dataset repository:

- `manifest.json`
- `geography/catalog.json`
- Every local asset path referenced by the geography catalogue, including `geography/assets/turkmenistan-waterways.geojson` when the waterways builder succeeds.

Check that the GeoJSON parses as a FeatureCollection, its recorded feature count matches the number of features, the retrieval timestamp and bounding box are present, and the OSM attribution and ODbL licence remain attached. Confirm that the public dataset is readable without credentials. A missing or unreadable asset is a publication failure; do not upgrade the corresponding module to `available` just because its map control exists.

The workflow can be started from the GitHub Actions page with **Run workflow** when a fresh publication is needed. It also runs on the configured weekly schedule and on changes to the publisher, validator, waterways builder, or this publication guide. Pull-request checks use deterministic unit fixtures and do not repeat live Overpass or ORNL MODIS downloads; the main-branch publication workflow performs those integration builds and validates the real assets before publishing. The repository secret `HF_TOKEN` must have write access to the target public dataset. Never place the token in source files or logs.


## Catalogue metadata quality gates

The validator requires every module to publish a plain-language method/limitations note and every dataset record to include provider, spatial resolution, temporal coverage, source URL, licence and limitations. The 3D elevation note is checked against the current 36 × 36 (1,296-point) mesh and its approximate 24–37 km sampling interval; the source DEM resolution must not be confused with mesh resolution. The climate note must list the five supported city locations. These checks prevent stale metadata from being republished to the Hugging Face mirror. The MODIS MOD13Q1 city sample builder retains only MODLAND QA bits 0–1 equal to 00 and VI usefulness bits 2–5 equal to 0 or 1; it requires at least 8 quality-approved years out of 10 for each of the five city-centred windows. Its 4 km × 4 km sampling window is a city-level reference, not a national area-weighted desertification estimate.
