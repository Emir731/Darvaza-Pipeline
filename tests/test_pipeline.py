"""Unit tests for manifest validation and pipeline metadata helpers."""
import json
import sys
import unittest
import os
import numpy as np
import tempfile
from unittest.mock import patch
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import discover_scenes as pipeline
import process_rasters as raster_pipeline
import update_fire_history as fire_history
from validate_manifest import validate


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {
            "schema_version": "1.0.0",
            "generated_at": "2026-01-02T03:04:05Z",
            "is_sample": False,
            "aoi": {
                "id": "darvaza-crater", "name": "Darvaza gas crater",
                "region": "Ahal", "country": "Turkmenistan",
                "center": {"lat": 40.2525, "lon": 58.4396},
                "bbox": [58.42, 40.24, 58.46, 40.265], "crs": "EPSG:4326",
            },
            "sources": [{
                "id": "landsat-c2-l2", "name": "Landsat 8/9", "provider": "NASA/USGS",
                "instrument": "OLI/TIRS", "product_family": "C2 L2",
                "sensing": "optical_thermal", "has_thermal_band": True,
                "auth_method": "public STAC", "repository_url": None,
                "status": "healthy", "last_checked": "2026-01-02T03:04:05Z",
                "last_successful_acquisition": None, "scene_count": 0,
            }],
            "observations": [], "before_after_pairs": [], "change_products": [],
            "pipeline_runs": [], "time_series": {
                "thermal_activity": None, "crater_footprint": None, "surface_change": None,
            },
        }

    def test_iso_normalizes_utc(self):
        self.assertEqual(pipeline.iso("2026-01-02T03:04:05Z"), "2026-01-02T03:04:05Z")

    def test_iso_rejects_invalid(self):
        self.assertIsNone(pipeline.iso("not-a-date"))

    def test_aoi_bbox_is_ordered(self):
        west, south, east, north = pipeline.BBOX
        self.assertLess(west, east)
        self.assertLess(south, north)


    def test_user_geojson_aoi_polygon_is_closed_and_has_valid_bounds(self):
        geometry = pipeline.AOI_GEOMETRY
        self.assertEqual(geometry["type"], "Polygon")
        ring = geometry["coordinates"][0]
        self.assertGreaterEqual(len(ring), 4)
        self.assertEqual(ring[0], ring[-1])
        west, south, east, north = pipeline.BBOX
        self.assertLess(west, east)
        self.assertLess(south, north)

    def test_aoi_pixel_mask_keeps_polygon_interior_and_excludes_bbox_corner(self):
        projector = raster_pipeline.Transformer.from_crs("EPSG:4326", raster_pipeline.TARGET_CRS, always_xy=True)
        center_x, center_y = projector.transform(58.4396, 40.2525)
        transform = raster_pipeline.from_origin(center_x - 2500, center_y + 2500, 10, 10)
        mask = raster_pipeline.aoi_pixel_mask((500, 500), transform)
        self.assertTrue(mask.any())
        self.assertLess(mask.mean(), 1.0)

    def test_sentinel1_rtc_bands_are_exposed_without_collection_field(self):
        item = {
            "id": "S1_TEST_rtc",
            "assets": {
                "vv": {"href": "https://example.invalid/vv.tif", "type": "image/tiff"},
                "vh": {"href": "https://example.invalid/vh.tif", "type": "image/tiff"},
            },
        }
        assets = pipeline.thumbnail_asset(item, "sentinel-1-rtc")
        self.assertEqual({x["band"] for x in assets}, {"vv", "vh"})

    def test_landsat_mask_excludes_cloud_and_fill_bits(self):
        qa = [0, 1, 8, 16, 32, 63, float("nan")]
        self.assertEqual(raster_pipeline.landsat_clear_mask(qa).tolist(),
                         [True, False, False, False, False, False, False])

    def test_sentinel2_mask_excludes_invalid_classes(self):
        scl = [0, 1, 2, 3, 4, 8, 9, 10, 11, float("nan")]
        self.assertEqual(raster_pipeline.sentinel2_clear_mask(scl).tolist(),
                         [False, False, True, False, True, False, False, False, False, False])

    def test_unmasked_landsat_qa_read_preserves_zero_clear_pixels(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "qa.tif"
            profile = {
                "driver": "GTiff", "height": 100, "width": 100, "count": 1,
                "dtype": "uint16", "crs": "EPSG:4326",
                "transform": raster_pipeline.from_origin(58.40, 40.28, 0.0008, 0.0006),
                "nodata": 0,
            }
            with raster_pipeline.rasterio.open(path, "w", **profile) as dataset:
                dataset.write(np.zeros((100, 100), dtype="uint16"), 1)
            values, _, _ = raster_pipeline.read_band(
                str(path), [58.40, 40.22, 58.48, 40.28], 30,
                raster_pipeline.Resampling.nearest, masked=False,
            )
            self.assertTrue(np.isfinite(values).any())
            self.assertTrue(np.all(values[np.isfinite(values)] == 0))
            self.assertTrue(raster_pipeline.landsat_clear_mask(values).any())

    def test_mndwi_uses_valid_denominator(self):
        result = raster_pipeline.calculate_mndwi([0.3, 0.1, 0.2], [0.1, 0.3, -0.2])
        self.assertAlmostEqual(float(result[0]), 0.5, places=5)
        self.assertAlmostEqual(float(result[1]), -0.5, places=5)
        self.assertTrue(__import__("numpy").isnan(result[2]))

    def test_raster_writer_creates_cloud_optimized_geotiff(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tif"
            values = np.arange(10000, dtype="float32").reshape(100, 100)
            raster_pipeline.save_raster(
                path, values, raster_pipeline.from_origin(500000, 4500000, 30, 30), 30,
                {"test": "COG validation"},
            )
            with raster_pipeline.rasterio.open(path) as dataset:
                self.assertEqual(dataset.tags(ns="IMAGE_STRUCTURE").get("LAYOUT"), "COG")
                self.assertEqual(dataset.crs.to_string(), "EPSG:32640")

    def test_landsat_st_b10_converts_dn_to_kelvin_and_masks_fill(self):
        result = raster_pipeline.calculate_landsat_surface_temperature(
            [0, 1, 292, 293, 30000, 65536, float("nan")]
        )
        self.assertTrue(np.isnan(result[0]))
        self.assertTrue(np.isnan(result[1]))
        self.assertTrue(np.isnan(result[2]))
        self.assertAlmostEqual(float(result[3]), 150.00148, places=5)
        self.assertAlmostEqual(float(result[4]), 251.5406, places=3)
        self.assertTrue(np.isnan(result[5]))
        self.assertTrue(np.isnan(result[6]))

    def test_landsat_st_b10_returns_kelvin_values(self):
        result = raster_pipeline.calculate_landsat_surface_temperature([45000])
        self.assertGreater(float(result[0]), 290.0)
        self.assertLess(float(result[0]), 310.0)

    def test_landsat_st_qa_applies_project_uncertainty_screen(self):
        result = raster_pipeline.landsat_st_uncertainty_mask([0, 100, 300, 301, -9999, float("nan")])
        self.assertEqual(result.tolist(), [True, True, True, False, False, False])

    def test_change_calculation_masks_nodata_and_reports_statistics(self):
        before = np.array([[1.0, 2.0, -9999.0], [4.0, np.nan, 6.0]], dtype=np.float32)
        after = np.array([[2.0, 4.0, 3.0], [7.0, 5.0, 8.0]], dtype=np.float32)
        delta, valid, stats = raster_pipeline.calculate_change(before, after)
        self.assertEqual(valid.tolist(), [[True, True, False], [True, False, True]])
        self.assertTrue(np.isnan(delta[0, 2]))
        self.assertEqual(stats["mean"], 2.0)
        self.assertEqual(stats["median"], 2.0)
        self.assertEqual(stats["mean_absolute_change"], 2.0)

    def test_change_calculation_rejects_misaligned_arrays(self):
        with self.assertRaisesRegex(ValueError, "identical array shapes"):
            raster_pipeline.calculate_change(np.ones((2, 2)), np.ones((3, 2)))

    def test_change_calculation_reports_common_valid_pixel_count(self):
        before = np.array([[1.0, -9999.0], [2.0, 3.0]], dtype=np.float32)
        after = np.array([[2.0, 4.0], [3.0, 5.0]], dtype=np.float32)
        _delta, valid, stats = raster_pipeline.calculate_change(before, after)
        self.assertEqual(int(valid.sum()), 3)
        self.assertEqual(stats["valid_pixel_count"], 3)

    def test_firms_history_keeps_checked_zero_detection_days(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            previous = root / "previous.json"
            output = root / "history.json"
            manifest.write_text(json.dumps({
                "fire_detection_summary": {
                    "checked_at": "2026-11-17T05:00:00Z",
                    "feeds": {
                        "VIIRS_SNPP_NRT": {
                            "status": "checked",
                            "daily": [
                                {"date": "2026-11-16", "detections": 0},
                                {"date": "2026-11-17", "detections": 2}
                            ]
                        },
                        "MODIS_NRT": {"status": "failed"}
                    }
                }
            }), encoding="utf-8")
            previous.write_text(json.dumps({"feeds": {"VIIRS_SNPP_NRT": [
                {"date": "2026-11-15", "detections": 1}
            ]}}), encoding="utf-8")
            result = fire_history.update_history(manifest, previous, output)
            rows = result["feeds"]["VIIRS_SNPP_NRT"]
            self.assertEqual([row["detections"] for row in rows], [1, 0, 2])
            self.assertNotIn("MODIS_NRT", result["feeds"])
            self.assertTrue(output.is_file())

    def test_vv_backscatter_converts_linear_power_to_db(self):
        result = raster_pipeline.calculate_vv_db([1.0, 0.1, 0.0, -32768.0, float("nan")])
        self.assertAlmostEqual(float(result[0]), 0.0, places=5)
        self.assertAlmostEqual(float(result[1]), -10.0, places=5)
        self.assertTrue(__import__("numpy").isnan(result[2]))
        self.assertTrue(__import__("numpy").isnan(result[3]))
        self.assertTrue(__import__("numpy").isnan(result[4]))

    def test_firms_csv_is_written_inside_publishable_assets_directory(self):
        class FakeResponse:
            text = ("latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,"
                    "satellite,instrument,confidence,version,bright_ti5,frp,daynight\n"
                    "40.2525,58.4396,320,0.4,0.4,2026-11-16,1200,N,VIIRS,n,2,280,1.2,D\n")
            def raise_for_status(self):
                return None

        class FakeSession:
            def get(self, *args, **kwargs):
                return FakeResponse()

        with tempfile.TemporaryDirectory() as directory:
            asset_root = Path(directory) / "build" / "assets"
            asset_root.mkdir(parents=True)
            with patch.object(pipeline, "ASSET_ROOT", asset_root), patch.object(pipeline, "SESSION", FakeSession()), patch.dict(os.environ, {"FIRMS_MAP_KEY": "test-key"}):
                observations, error = pipeline.discover_firms("viirs-375m", "VIIRS_SNPP_NRT", 375)
            self.assertIsNone(error)
            self.assertEqual(len(observations), 1)
            relative = observations[0]["assets"][0]["href"]
            self.assertTrue((Path(directory) / "build" / relative).is_file())

    def test_valid_empty_manifest(self):
        self.assertTrue(validate(self.manifest))

    def test_rejects_unknown_observation_source(self):
        data = deepcopy(self.manifest)
        data["observations"] = [{
            "id": "scene", "source_id": "unknown", "scene_id": "scene",
            "acquired_at": "2026-01-02T00:00:00Z", "processed_at": None,
            "processing_version": "discovery", "cloud_cover_pct": None,
            "valid_pixel_pct": None, "crs": "EPSG:4326", "resolution_m": 30,
            "quality_flags": [], "assets": [],
            "provenance": {
                "pipeline_repository": None, "commit_sha": None, "run_id": None,
                "processing_version": "discovery", "input_scene_ids": [],
                "software": [], "published_at": None,
            },
        }]
        with self.assertRaisesRegex(ValueError, "Unknown source id"):
            validate(data)

    def test_rejects_invalid_bbox(self):
        data = deepcopy(self.manifest)
        data["aoi"]["bbox"] = [1, 2, 0, 3]
        with self.assertRaisesRegex(ValueError, "bbox"):
            validate(data)


if __name__ == "__main__":
    unittest.main()
