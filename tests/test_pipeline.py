"""Unit tests for manifest validation and pipeline metadata helpers."""
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from datetime import date

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import discover_scenes as pipeline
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

    def test_firms_lookback_is_bounded_to_api_limit(self):
        self.assertGreaterEqual(pipeline.FIRMS_DAYS, 1)
        self.assertLessEqual(pipeline.FIRMS_DAYS, 30)

    def test_firms_windows_respect_five_day_api_limit(self):
        windows = pipeline.firms_query_windows(10, date(2026, 11, 18))
        self.assertEqual(windows, [("2026-11-09", 5), ("2026-11-14", 5)])
        self.assertTrue(all(1 <= span <= 5 for _, span in windows))

    def test_aoi_bbox_is_ordered(self):
        west, south, east, north = pipeline.BBOX
        self.assertLess(west, east)
        self.assertLess(south, north)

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

    def test_stac_observation_preserves_scene_geometry_and_bbox(self):
        item = {
            "id": "LC08_TEST_SCENE",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[58.40, 40.20], [58.50, 40.20],
                                 [58.50, 40.30], [58.40, 40.30],
                                 [58.40, 40.20]]],
            },
            "bbox": [58.40, 40.20, 58.50, 40.30],
            "properties": {
                "datetime": "2026-01-02T03:04:05Z",
                "proj:epsg": 32640,
                "eo:cloud_cover": 12.5,
            },
        }
        observation = pipeline.observation_from_stac(item, "landsat-c2-l2", 30)
        self.assertEqual(observation["geometry"], item["geometry"])
        self.assertEqual(observation["bbox"], item["bbox"])
        data = deepcopy(self.manifest)
        data["observations"] = [observation]
        self.assertTrue(validate(data))

    def test_stac_observation_ignores_invalid_bbox(self):
        item = {
            "id": "LC08_BAD_BBOX",
            "geometry": None,
            "bbox": [58.50, 40.30, 58.40, 40.20],
            "properties": {"datetime": "2026-01-02T03:04:05Z"},
        }
        observation = pipeline.observation_from_stac(item, "landsat-c2-l2", 30)
        self.assertNotIn("bbox", observation)
        self.assertNotIn("geometry", observation)

    def test_rejects_invalid_bbox(self):
        data = deepcopy(self.manifest)
        data["aoi"]["bbox"] = [1, 2, 0, 3]
        with self.assertRaisesRegex(ValueError, "bbox"):
            validate(data)


if __name__ == "__main__":
    unittest.main()
