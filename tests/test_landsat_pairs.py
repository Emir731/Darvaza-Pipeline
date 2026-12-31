import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_origin

from scripts.process_landsat_pairs import build_pairs, _crater_preview_window, _write_layer_preview


class LandsatPairTests(unittest.TestCase):
    def test_builds_common_grid_before_after_and_delta_cogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transform = from_origin(500000, 4450000, 30, 30)
            rows = []
            for date, scene, value in (
                ("2024-01-10T06:00:00+00:00", "scene-before", 0.1),
                ("2024-02-10T06:00:00+00:00", "scene-after", 0.3),
            ):
                cog = root / f"{scene}.tif"
                data = np.full((24, 24), value, dtype=np.float32)
                with rasterio.open(
                    cog, "w", driver="GTiff", height=24, width=24, count=1,
                    dtype="float32", crs="EPSG:32640", transform=transform,
                    nodata=-9999.0,
                ) as dst:
                    dst.write(data, 1)
                rows.append({
                    "scene_id": scene,
                    "acquired_at": date,
                    "products": {"ndvi": {"cog": cog.name}},
                })
            report = root / "processing-report.json"
            report.write_text(json.dumps({"generated_at": "2024-02-10T06:00:00+00:00", "results": rows}))
            result = build_pairs(report, root, root / "change")
            self.assertEqual(result["pair_count"], 1)
            pair = result["pairs"][0]
            self.assertEqual(pair["product"], "ndvi")
            self.assertGreaterEqual(pair["common_valid_pixel_pct"], 99.0)
            for filename in [*pair["files"].values(), pair["preview"], *pair["layer_previews"].values()]:
                self.assertTrue((root / "change" / filename).is_file())
            with rasterio.open(root / "change" / pair["files"]["delta"]) as ds:
                self.assertEqual(ds.crs.to_string(), "EPSG:32640")
                self.assertEqual(ds.tags()["scientific_status"], "exploratory_not_independently_validated")
                self.assertTrue(np.allclose(ds.read(1), 0.2, atol=1e-5))

    def test_preview_crop_centres_on_darvaza(self):
        values = np.ones((200, 200), dtype=np.float32)
        valid = np.ones((200, 200), dtype=bool)
        transform = from_origin(619000, 4459800, 30, 30)
        cropped, cropped_valid, cropped_transform, applied = _crater_preview_window(values, valid, transform)
        self.assertTrue(applied)
        self.assertLess(cropped.shape[0], values.shape[0])
        self.assertLess(cropped.shape[1], values.shape[1])
        self.assertEqual(cropped.shape, cropped_valid.shape)
        self.assertEqual(cropped_transform.a, 30)
        self.assertEqual(cropped_transform.e, -30)

    def test_delta_preview_is_transparent_pixel_only_overlay_with_measured_scale(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "delta.png"
            values = np.array([[-0.02, 0.0], [0.01, 0.04]], dtype=np.float32)
            valid = np.array([[True, False], [True, True]])
            limit = _write_layer_preview(
                values, valid, output, "MNDWI difference", ("MNDWI", -0.5, 0.5, "RdBu_r"),
                delta=True,
            )
            expected_limit = float(np.nanpercentile(np.abs(values[valid]), 98))
            self.assertAlmostEqual(limit, expected_limit, places=6)
            self.assertGreater(limit, 0.039)
            self.assertLessEqual(limit, 0.04)
            with Image.open(output).convert("RGBA") as image:
                self.assertEqual(image.size, (2, 2))
                alpha = np.asarray(image)[:, :, 3]
                self.assertEqual(int(alpha[0, 1]), 0)
                self.assertGreater(int(alpha[0, 0]), 0)
                self.assertGreater(int(alpha[1, 0]), 0)
                self.assertGreater(int(alpha[1, 1]), 0)

    def test_rejects_short_temporal_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "processing-report.json"
            report.write_text(json.dumps({"results": [
                {"scene_id": "a", "acquired_at": "2024-01-01T00:00:00+00:00", "products": {}},
                {"scene_id": "b", "acquired_at": "2024-01-20T00:00:00+00:00", "products": {}},
            ]}))
            result = build_pairs(report, root, root / "change")
            self.assertEqual(result["pair_count"], 0)
            self.assertEqual(len(result["skipped"]), 1)


if __name__ == "__main__":
    unittest.main()
