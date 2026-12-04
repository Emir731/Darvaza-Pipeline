"""Regression tests for automatic satellite/year/month dataset organization."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sync_huggingface_dataset import (
    collect_asset_paths,
    prune_missing_manifest_assets,
    satellite_asset_path,
    satellite_metadata,
)


class HuggingFaceSatelliteLayoutTests(unittest.TestCase):
    def test_landsat_is_grouped_by_mission_year_month(self):
        original = "assets/landsat-processing/LC09_20261202_ndvi.tif"
        metadata = {original: ("landsat", "2026", "12")}
        self.assertEqual(
            satellite_asset_path(original, metadata),
            "satellites/landsat/2026/12/landsat-processing/LC09_20261202_ndvi.tif",
        )

    def test_sentinel_missions_have_separate_folders(self):
        s1 = "assets/sentinel1/rtc/S1_20260115_vv.tif"
        s2 = "assets/sentinel2/candidates/S2_20260115_mask.tif"
        metadata = {s1: ("sentinel-1", "2026", "01"), s2: ("sentinel-2", "2026", "01")}
        self.assertIn("satellites/sentinel-1/2026/01/", satellite_asset_path(s1, metadata))
        self.assertIn("satellites/sentinel-2/2026/01/", satellite_asset_path(s2, metadata))

    def test_metadata_uses_observation_source_and_acquisition_date(self):
        manifest = {
            "observations": [{
                "source_id": "sentinel-2-l2a",
                "acquired_at": "2025-07-19T07:15:00Z",
                "assets": [{"href": "assets/processed/scene-preview.tif"}],
            }]
        }
        self.assertEqual(
            satellite_metadata(manifest)["assets/processed/scene-preview.tif"],
            ("sentinel-2", "2025", "07"),
        )

    def test_firms_viirs_detection_is_classified_by_source_and_date(self):
        manifest = {
            "observations": [{
                "source_id": "viirs-375m",
                "acquired_at": "2026-11-29T00:00:00Z",
                "assets": [{"href": "assets/firms/viirs-375m/2026-11-29.csv"}],
            }]
        }
        self.assertEqual(
            satellite_asset_path(
                "assets/firms/viirs-375m/2026-11-29.csv",
                satellite_metadata(manifest),
            ),
            "satellites/viirs/2026/11/firms/viirs-375m/2026-11-29.csv",
        )

    def test_existing_satellite_paths_are_idempotent(self):
        path = "satellites/landsat/2024/03/landsat-processing/scene.tif"
        self.assertEqual(path, satellite_asset_path(path, {}))
        found = set()
        collect_asset_paths({"href": path}, found)
        self.assertEqual(found, {path})

    def test_geography_assets_keep_their_own_archive(self):
        original = "geography/assets/turkmenistan-waterways.geojson"
        self.assertTrue(
            satellite_asset_path(original, {}).startswith("geography-assets-sharded/")
        )

    def test_unknown_dates_are_not_guessed(self):
        original = "assets/unknown/product.bin"
        self.assertEqual(
            satellite_asset_path(original, {}),
            "satellites/unclassified/undated/undated/unknown/product.bin",
        )

    def test_dangling_reference_is_removed_but_existing_remote_is_kept(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            local = root / "assets" / "present.tif"
            local.parent.mkdir()
            local.write_bytes(b"data")
            manifest = {
                "observations": [{
                    "assets": [
                        {"href": "assets/present.tif"},
                        {"href": "assets/missing.csv"},
                        {"href": "assets/remote-only.tif"},
                    ]
                }]
            }
            missing = []
            prune_missing_manifest_assets(
                manifest, root, {"assets/remote-only.tif"}, missing
            )
            self.assertEqual(missing, ["assets/missing.csv"])
            self.assertEqual(
                [item["href"] for item in manifest["observations"][0]["assets"]],
                ["assets/present.tif", "assets/remote-only.tif"],
            )
            self.assertTrue(local.is_file())


if __name__ == "__main__":
    unittest.main()
