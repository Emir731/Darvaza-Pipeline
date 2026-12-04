"""Regression tests for non-destructive Hugging Face asset sharding."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sync_huggingface_dataset import (
    collect_asset_paths,
    prune_missing_manifest_assets,
    shard_asset_path,
)


class HuggingFaceShardingTests(unittest.TestCase):
    def test_landsat_assets_move_to_sibling_shard_root(self):
        original = "assets/landsat-processing/scene_ndvi_cog.tif"
        sharded = shard_asset_path(original)
        self.assertTrue(sharded.startswith("assets-sharded/landsat-processing/"))
        self.assertNotIn("assets/landsat-processing/", sharded)
        self.assertEqual(sharded, shard_asset_path(original))

    def test_geography_assets_use_separate_shard_root(self):
        original = "geography/assets/turkmenistan-waterways.geojson"
        sharded = shard_asset_path(original)
        self.assertTrue(sharded.startswith("geography-assets-sharded/"))
        self.assertEqual(sharded, shard_asset_path(original))

    def test_existing_sharded_paths_are_stable(self):
        original = "assets-sharded/landsat-processing/ab/file.tif"
        self.assertEqual(original, shard_asset_path(original))

    def test_collector_recognizes_sharded_manifest_paths(self):
        data = {
            "assets": [
                {"href": "assets-sharded/landsat-processing/ab/file.tif"},
                {"href": "geography-assets-sharded/ab/water.geojson"},
            ]
        }
        found = set()
        collect_asset_paths(data, found)
        self.assertEqual(found, {
            "assets-sharded/landsat-processing/ab/file.tif",
            "geography-assets-sharded/ab/water.geojson",
        })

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
