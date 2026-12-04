"""Offline unit tests for the Landsat raster-processing stage."""
import sys
import unittest
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import rasterio
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import process_landsat as raster_stage


class MndwiTests(unittest.TestCase):
    def test_thermal_asset_key_supports_landsat_8_9_and_4_7(self):
        self.assertEqual(raster_stage.thermal_asset_key({"lwir11": object()}), "lwir11")
        self.assertEqual(raster_stage.thermal_asset_key({"lwir": object()}), "lwir")
        self.assertIsNone(raster_stage.thermal_asset_key({}))

    def test_scaled_reflectance_formula(self):
        green = np.array([[15000]], dtype=np.uint16)
        swir = np.array([[10000]], dtype=np.uint16)
        qa = np.array([[0]], dtype=np.uint16)
        result, valid = raster_stage.compute_mndwi(green, swir, qa)
        expected = ((15000 * 0.0000275 - 0.2) - (10000 * 0.0000275 - 0.2)) / (
            (15000 * 0.0000275 - 0.2) + (10000 * 0.0000275 - 0.2)
        )
        self.assertTrue(valid[0, 0])
        self.assertAlmostEqual(float(result[0, 0]), expected, places=6)

    def test_all_qa_bad_bits_are_masked(self):
        green = np.full((1, 6), 15000, dtype=np.uint16)
        swir = np.full((1, 6), 10000, dtype=np.uint16)
        qa = np.array([[1, 2, 4, 8, 16, 32]], dtype=np.uint16)
        result, valid = raster_stage.compute_mndwi(green, swir, qa)
        self.assertFalse(valid.any())
        self.assertTrue(np.isnan(result).all())

    def test_masked_band_pixels_are_invalid(self):
        green = np.ma.array([[15000, 15000]], mask=[[False, True]])
        swir = np.ma.array([[10000, 10000]], mask=[[False, False]])
        qa = np.ma.array([[0, 0]], mask=[[False, False]])
        _, valid = raster_stage.compute_mndwi(green, swir, qa)
        self.assertEqual(valid.tolist(), [[True, False]])

    def test_zero_denominator_is_invalid(self):
        # DN 7273 scales to approximately zero reflectance for both bands.
        band = np.array([[7273]], dtype=np.uint16)
        qa = np.array([[0]], dtype=np.uint16)
        _, valid = raster_stage.compute_mndwi(band, band, qa)
        self.assertFalse(valid[0, 0])

    def test_shape_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "identical shapes"):
            raster_stage.compute_mndwi(
                np.zeros((2, 2)), np.zeros((2, 3)), np.zeros((2, 2))
            )

    def test_cog_writer_creates_cloud_optimized_geotiff(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test_mndwi_cog.tif"
            values = np.array([[0.2, -0.1], [0.4, 0.0]], dtype=np.float32)
            valid = np.array([[True, True], [True, False]])
            raster_stage.write_cog(
                values, valid, from_origin(500000, 4500000, 30, 30),
                "EPSG:32640", path, "synthetic-scene", "MNDWI", "index",
            )
            self.assertTrue(path.is_file())
            with rasterio.open(path) as ds:
                self.assertEqual(ds.tags(ns="IMAGE_STRUCTURE").get("LAYOUT"), "COG")
                self.assertEqual(ds.tags().get("source_scene_id"), "synthetic-scene")
                self.assertEqual(ds.nodata, -9999.0)
                self.assertEqual(ds.count, 1)

    def test_ndvi_uses_nir_and_red_reflectance(self):
        nir = np.array([[18000]], dtype=np.uint16)
        red = np.array([[10000]], dtype=np.uint16)
        qa = np.array([[0]], dtype=np.uint16)
        values, valid = raster_stage.normalized_difference(nir, red, qa)
        n = 18000 * 0.0000275 - 0.2
        r = 10000 * 0.0000275 - 0.2
        self.assertTrue(valid[0, 0])
        self.assertAlmostEqual(float(values[0, 0]), (n - r) / (n + r), places=6)

    def test_surface_temperature_scaling_and_uncertainty_mask(self):
        temp_dn = np.array([[40000, 40000]], dtype=np.uint16)
        st_qa = np.array([[100, 800]], dtype=np.uint16)
        qa_pixel = np.array([[0, 0]], dtype=np.uint16)
        values, valid = raster_stage.compute_surface_temperature(temp_dn, st_qa, qa_pixel)
        expected_c = 40000 * 0.00341802 + 149.0 - 273.15
        self.assertTrue(valid[0, 0])
        self.assertFalse(valid[0, 1])
        self.assertAlmostEqual(float(values[0, 0]), expected_c, places=5)
        self.assertTrue(np.isnan(values[0, 1]))

    def test_surface_temperature_masks_clouds(self):
        temp_dn = np.array([[40000]], dtype=np.uint16)
        st_qa = np.array([[100]], dtype=np.uint16)
        qa_pixel = np.array([[8]], dtype=np.uint16)
        _, valid = raster_stage.compute_surface_temperature(temp_dn, st_qa, qa_pixel)
        self.assertFalse(valid[0, 0])

    def test_date_spread_preserves_all_distinct_scenes(self):
        items = [
            SimpleNamespace(id="older", datetime=datetime(2026, 1, 2, tzinfo=timezone.utc)),
            SimpleNamespace(id="newer", datetime=datetime(2026, 1, 29, tzinfo=timezone.utc)),
            SimpleNamespace(id="feb", datetime=datetime(2026, 2, 3, tzinfo=timezone.utc)),
            SimpleNamespace(id="no-date", datetime=None),
        ]
        selected = raster_stage.select_date_spread(items)
        self.assertEqual([x.id for x in selected], ["feb", "newer", "older"])


if __name__ == "__main__":
    unittest.main()
