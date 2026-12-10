import unittest
import numpy as np
import geopandas as gpd
from shapely.geometry import LineString
from scripts.process_remaining_geography_backups import (
    comparison_metrics, hillshade, vector_overlap_metrics, jrc_tile_names
)

class RemainingGeographyBackupTests(unittest.TestCase):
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
