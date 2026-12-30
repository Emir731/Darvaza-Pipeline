import unittest
import ast
import json
import tempfile
from pathlib import Path
import numpy as np
import geopandas as gpd
from shapely.geometry import LineString
from scripts.process_elevation_backups import determine_overall_status
from scripts.process_remaining_geography_backups import (
    comparison_metrics, hillshade, vector_overlap_metrics, jrc_tile_names,
    WORLD_COVER_TO_BROAD_CLASS, IO_LULC_TO_BROAD_CLASS, landsat_ndwi,
    rasterio_env_options, water_catalogue_endpoints, cached_module_report,
    jrc_monthly_urls
)

class RemainingGeographyBackupTests(unittest.TestCase):
    def test_successful_module_checkpoint_is_reused_only_with_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "rivers.geojson").write_text("{}", encoding="utf-8")
            (folder / "report.json").write_text(json.dumps({
                "module_id": "rivers", "status": "processed_review_pending",
                "outputs": ["rivers.geojson"]
            }), encoding="utf-8")
            self.assertIsNotNone(cached_module_report(folder, "rivers"))
            (folder / "failure.json").write_text("{}", encoding="utf-8")
            self.assertIsNone(cached_module_report(folder, "rivers"))

    def test_checkpoint_with_missing_output_is_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "report.json").write_text(json.dumps({
                "module_id": "water", "status": "processed_review_pending",
                "outputs": ["missing.tif"]
            }), encoding="utf-8")
            self.assertIsNone(cached_module_report(folder, "water"))
    def test_raster_to_grid_resampling_is_never_passed_as_crs(self):
        source = Path("scripts/process_remaining_geography_backups.py").read_text()
        tree = ast.parse(source)
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "raster_to_grid"
        ]
        self.assertGreaterEqual(len(calls), 7)
        for call in calls:
            self.assertLessEqual(
                len(call.args), 4,
                "Pass resampling by keyword; the fifth positional argument is CRS.",
            )
    def test_public_s3_assets_use_unsigned_access_without_global_credentials(self):
        self.assertEqual(
            rasterio_env_options("s3://public-bucket/path/tile.tif"),
            {"AWS_NO_SIGN_REQUEST": "YES"},
        )
        self.assertEqual(rasterio_env_options("https://example.org/tile.tif"), {})

    def test_landsat_catalogue_uses_signed_planetary_computer_first(self):
        endpoints = water_catalogue_endpoints("landsat-c2-l2")
        self.assertEqual(endpoints[0][0], "Planetary Computer")
        self.assertTrue(endpoints[0][2])
        self.assertEqual(endpoints[1][0], "Earth Search")

    def test_sentinel2_keeps_public_earth_search_first(self):
        endpoints = water_catalogue_endpoints("sentinel-2-l2a")
        self.assertEqual(endpoints[0][0], "Earth Search")
        self.assertFalse(endpoints[0][2])

    def test_hillshade_is_bounded(self):
        y, x = np.mgrid[0:8, 0:8]
        z = (x * 10 + y * 3).astype(np.float32)
        result = hillshade(z, 30, 30)
        self.assertEqual(result.shape, z.shape)
        self.assertTrue(np.isfinite(result).all())
        self.assertGreaterEqual(float(result.min()), 0.0)
        self.assertLessEqual(float(result.max()), 1.0)

    def test_river_network_overlap_is_measured(self):
        primary = gpd.GeoDataFrame(
            geometry=[LineString([(0, 0), (1, 1)])], crs="EPSG:4326"
        )
        backup = gpd.GeoDataFrame(
            geometry=[LineString([(0, 0.001), (1, 1.001)])], crs="EPSG:4326"
        )
        result = vector_overlap_metrics(primary, backup, tolerance_m=500)
        self.assertEqual(result["status"], "compared_with_tolerance_not_ground_truth")
        self.assertGreater(result["primary_length_within_backup_buffer_pct"], 90)

    def test_jrc_tile_names_use_northwest_latitude_edges(self):
        tiles = jrc_tile_names((52.0, 35.0, 56.8, 42.5))
        self.assertEqual(tiles, ["50E_50N", "50E_40N"])

    def test_jrc_monthly_history_uses_official_public_v15_listing_first(self):
        urls = jrc_monthly_urls("50E_40N", 2024, 12)
        self.assertEqual(
            urls[0],
            "https://s3.waw4-1.cloudferro.com/swift/v1/global-surface-water/download2024/monthlyhistory/VER1-5/2024/2024_12/monthlyhistory_50E_40N_v1_5_2024_12.tif",
        )
        self.assertIn("data.source.coop", urls[1])
        self.assertIn("/MonthlyHistory/2024/2024_12/", urls[2])

    def test_land_cover_crosswalk_matches_published_io_lulc_legend(self):
        self.assertEqual(IO_LULC_TO_BROAD_CLASS, {
            1: 1, 2: 2, 4: 8, 5: 4, 7: 5, 8: 6, 9: 7, 11: 3
        })
        self.assertNotIn(10, IO_LULC_TO_BROAD_CLASS)  # clouds/no information
        self.assertEqual(WORLD_COVER_TO_BROAD_CLASS[80], 1)
        self.assertEqual(WORLD_COVER_TO_BROAD_CLASS[40], 4)
        self.assertEqual(WORLD_COVER_TO_BROAD_CLASS[50], 5)

    def test_elevation_coverage_without_downloaded_items_is_not_success(self):
        rows = [{
            "status": "downloaded_and_processed",
            "coverage_fraction": 1.0,
            "valid_pixels": 177422,
            "used_items": [],
        }]
        self.assertEqual(
            determine_overall_status(rows),
            "no_backup_passed_download_and_coverage_gate",
        )

    def test_elevation_backup_requires_a_real_downloaded_item(self):
        rows = [{
            "status": "downloaded_and_processed",
            "coverage_fraction": 1.0,
            "valid_pixels": 177422,
            "used_items": [{"item_id": "real-tile"}],
        }]
        self.assertEqual(
            determine_overall_status(rows),
            "processed_backups_available_review_pending",
        )

    def test_landsat_ndwi_uses_scale_and_masks_cloud_bits(self):
        green = np.array([[12000, 12000]], dtype=np.float32)
        nir = np.array([[8000, 8000]], dtype=np.float32)
        qa = np.array([[0, 1 << 3]], dtype=np.uint16)
        ndwi, valid = landsat_ndwi(green, nir, qa)
        self.assertTrue(valid[0, 0])
        self.assertFalse(valid[0, 1])
        self.assertAlmostEqual(float(ndwi[0, 0]), 0.7333333, places=5)

    def test_water_classification_metrics(self):
        reference = np.zeros((10, 10), dtype=float)
        candidate = np.zeros((10, 10), dtype=float)
        reference.flat[:40] = 1
        candidate.flat[:35] = 1
        candidate.flat[40] = 1
        result = comparison_metrics(reference, candidate)
        self.assertEqual(result["status"], "compared_not_ground_truth")
        self.assertEqual(result["overlap_pixels"], 100)
        self.assertEqual(result["true_positive"], 35)
        self.assertEqual(result["false_negative"], 5)

if __name__ == "__main__":
    unittest.main()
