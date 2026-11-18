"""Tests for publishing processed raster assets into the website manifest."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from publish_processing import publish
from merge_processing import merge


class PublishingTests(unittest.TestCase):
    def manifest(self):
        return {
            "schema_version": "1.0.0",
            "generated_at": "2026-11-17T00:00:00Z",
            "is_sample": False,
            "aoi": {
                "id": "darvaza-crater", "name": "Darvaza gas crater",
                "region": "Ahal", "country": "Turkmenistan",
                "center": {"lat": 40.252, "lon": 58.439},
                "bbox": [58.4, 40.22, 58.48, 40.28], "crs": "EPSG:4326",
            },
            "sources": [{
                "id": "landsat-c2-l2", "name": "Landsat 8/9",
                "provider": "NASA / USGS", "instrument": "OLI / TIRS",
                "product_family": "Collection 2 Level-2",
                "sensing": "optical_thermal", "has_thermal_band": True,
                "auth_method": "Public STAC", "repository_url": None,
                "status": "healthy", "last_checked": None,
                "last_successful_acquisition": None, "scene_count": 1,
            }],
            "observations": [{
                "id": "landsat-c2-l2:scene-1", "source_id": "landsat-c2-l2",
                "scene_id": "scene-1", "acquired_at": "2026-11-01T00:00:00Z",
                "processed_at": None, "processing_version": "catalogue-discovery/0.1",
                "cloud_cover_pct": 2.0, "valid_pixel_pct": None,
                "crs": "EPSG:32640", "resolution_m": 30,
                "quality_flags": [{"code": "DISCOVERY_ONLY", "severity": "info", "message": "metadata only"}],
                "assets": [],
                "provenance": {
                    "pipeline_repository": "https://github.com/Emir731/Darvaza-Pipeline",
                    "commit_sha": None, "run_id": None,
                    "processing_version": "catalogue-discovery/0.1",
                    "input_scene_ids": ["scene-1"], "software": [], "published_at": None,
                },
            }],
            "before_after_pairs": [], "change_products": [], "pipeline_runs": [],
            "time_series": {"thermal_activity": None, "crater_footprint": None, "surface_change": None},
        }

    def test_publishes_matching_scene_assets_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            assets = root / "central" / "assets" / "landsat-processing"
            source.mkdir()
            for name in ("scene_ndvi_cog.tif", "scene_ndvi_preview.png", "scene_lst_cog.tif", "scene_lst_preview.png"):
                (source / name).write_bytes(b"fake-raster-placeholder")
            manifest_path = root / "central" / "manifest.json"
            manifest_path.parent.mkdir(parents=True)
            manifest_path.write_text(json.dumps(self.manifest()))
            report_path = root / "processing-report.json"
            report_path.write_text(json.dumps({
                "generated_at": "2026-11-18T00:00:00Z",
                "selected_count": 1, "processed_count": 1, "failed_count": 0,
                "results": [{
                    "scene_id": "scene-1", "valid_pixel_pct": 91.25,
                    "acquired_at": "2026-11-01T00:00:00Z",
                    "products": {
                        "ndvi": {"label": "NDVI", "valid_pixel_pct": 92.0, "cog": "scene_ndvi_cog.tif", "preview": "scene_ndvi_preview.png"},
                        "lst": {"label": "Land surface temperature", "valid_pixel_pct": 81.0, "cog": "scene_lst_cog.tif", "preview": "scene_lst_preview.png"},
                    },
                    "product_failures": [],
                }],
                "failures": [],
            }))
            result = publish(manifest_path, report_path, source, assets)
            self.assertEqual(result["published_count"], 1)
            self.assertEqual(result["unmatched_count"], 0)
            self.assertTrue((assets / "scene-1_ndvi_cog.tif").is_file())
            self.assertTrue((assets / "scene-1_lst_cog.tif").is_file())
            saved = json.loads(manifest_path.read_text())
            obs = saved["observations"][0]
            self.assertEqual(obs["valid_pixel_pct"], 91.25)
            self.assertEqual(obs["processing_version"], "landsat-environmental/0.2")
            self.assertEqual(obs["thermal_valid_pixel_pct"], 81.0)
            self.assertIsNotNone(obs["processed_at"])
            self.assertNotIn("DISCOVERY_ONLY", [x["code"] for x in obs["quality_flags"]])
            self.assertEqual({x["role"] for x in obs["assets"]}, {"preview", "cog"})
            self.assertIn("LAND_SURFACE_TEMP_NOT_FIRE_TEMP", [x["code"] for x in obs["quality_flags"]])
            self.assertEqual(saved["pipeline_runs"][-1]["status"], "success")

    def test_refuses_to_publish_without_manifest_match(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            (source / "cog.tif").write_bytes(b"x")
            (source / "preview.png").write_bytes(b"x")
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(self.manifest()))
            report_path = root / "report.json"
            report_path.write_text(json.dumps({
                "generated_at": "2026-11-18T00:00:00Z",
                "results": [{
                    "scene_id": "not-in-manifest", "valid_pixel_pct": 90,
                    "products": {"ndvi": {"cog": "cog.tif", "preview": "preview.png"}},
                }],
                "failures": [], "failed_count": 0,
            }))
            with self.assertRaisesRegex(RuntimeError, "No processed scenes matched"):
                publish(manifest_path, report_path, source, root / "assets")


    def test_merge_preserves_surface_temperature_statistics(self):
        previous = self.manifest()
        current = self.manifest()
        old = previous["observations"][0]
        old["processed_at"] = "2026-11-18T01:00:00Z"
        old["processing_version"] = "landsat-environmental/0.2"
        old["valid_pixel_pct"] = 91.0
        old["optical_valid_pixel_pct"] = 92.0
        old["thermal_valid_pixel_pct"] = 81.0
        old["surface_temperature_c"] = {
            "min": 21.2, "p10": 22.1, "median": 24.5,
            "mean": 24.8, "p90": 27.3, "max": 31.0,
            "valid_pixel_count": 1200, "units": "°C",
            "measurement": "land_surface_temperature",
            "interpretation": "AOI pixel distribution; not flame or crater-core temperature",
        }
        old["assets"] = [
            {"id": "scene-1-lst-preview", "role": "preview", "href": "assets/lst.png"},
            {"id": "scene-1-lst-cog", "role": "cog", "href": "assets/lst.tif"},
        ]

        merged = merge(previous, current)["manifest"]
        observation = merged["observations"][0]
        self.assertEqual(observation["surface_temperature_c"], old["surface_temperature_c"])
        self.assertEqual(observation["thermal_valid_pixel_pct"], 81.0)
        self.assertEqual({asset["id"] for asset in observation["assets"]}, {
            "scene-1-lst-preview", "scene-1-lst-cog"
        })


if __name__ == "__main__":
    unittest.main()
