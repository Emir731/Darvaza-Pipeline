# NISAR processing status

The NISAR workflow currently performs authenticated ASF DAAC GCOV catalogue discovery and conservative repeat-pass pairing by track, orbit direction, frame and acquisition date. It publishes candidate metadata to `regions/darvaza/nisar/index.json`.

**It does not yet download HDF5 products or publish before/after/change rasters.** A catalogue pair is not a processed pair. NISAR processing must validate the GCOV product's actual polarization dataset, coordinate grid, projection and quality-mask dataset before any pixel comparison. Missing masks, incompatible grids, insufficient overlap or absent repeat passes must fail closed. No synthetic raster or inferred crater-temperature measurement is generated.

Required Actions secret: `EDL_TOKEN` (NASA Earthdata Login bearer token). Existing `DATA_REPO_TOKEN` and `DATA_REPOSITORY` publish the JSON metadata only. Never commit credentials.
