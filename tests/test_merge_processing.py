"""Ensure discovery refreshes do not erase published raster products."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
from merge_processing import merge, is_processed
from test_publishing import PublishingTests


class MergeProcessingTests(unittest.TestCase):
    def test_preserves_processed_fields_assets_and_pipeline_runs(self):
        fixture = PublishingTests().manifest()
        previous = fixture
        old = previous["observations"][0]
        old.update({
            "processed_at": "2026-11-17T19:59:00Z",
            "processing_version": "landsat-environmental/0.2",
            "valid_pixel_pct": 95.5,
            "optical_valid_pixel_pct": 95.5,
            "thermal_valid_pixel_pct": 94.2,
            "quality_flags": [
                {"code": "QA_PIXEL_SCREENED", "severity": "info", "message": "QA applied"},
                {"code": "LAND_SURFACE_TEMP_NOT_FIRE_TEMP", "severity": "warning", "message": "LST caveat"},
            ],
            "assets": [
                {"id": "scene-1-thumbnail", "role": "thumbnail", "href": "thumb.jpg", "media_type": "image/jpeg"},
                {"id": "scene-1-ndvi-preview", "role": "preview", "href": "assets/ndvi.png", "media_type": "image/png"},
                {"id": "scene-1-ndvi-cog", "role": "cog", "href": "assets/ndvi.tif", "media_type": "image/tiff"},
            ],
        })
        old["provenance"]["processing_version"] = "landsat-environmental/0.2"
        old["provenance"]["published_at"] = "2026-11-17T19:59:00Z"
        previous["pipeline_runs"] = [{
            "id": "landsat-run-1", "source_id": "landsat-c2-l2",
            "started_at": "2026-11-17T19:50:00Z", "finished_at": "2026-11-17T19:59:00Z",
            "status": "partial", "stage_reached": "raster_processing",
            "scenes_discovered": 6, "scenes_published": 5,
            "processing_version": "landsat-environmental/0.2", "errors": [],
        }]

        current = PublishingTests().manifest()
        current_obs = current["observations"][0]
        current_obs["assets"] = [
            {"id": "scene-1-new-thumbnail", "role": "thumbnail", "href": "new-thumb.jpg", "media_type": "image/jpeg"}
        ]
        result = merge(previous, current)

        merged = result["manifest"]
        obs = merged["observations"][0]
        self.assertEqual(result["preserved_observations"], 1)
        self.assertEqual(obs["processing_version"], "landsat-environmental/0.2")
        self.assertEqual(obs["thermal_valid_pixel_pct"], 94.2)
        self.assertEqual({x["role"] for x in obs["assets"]}, {"thumbnail", "preview", "cog"})
        self.assertNotIn("DISCOVERY_ONLY", [x["code"] for x in obs["quality_flags"]])
        self.assertEqual(merged["pipeline_runs"][0]["id"], "landsat-run-1")

    def test_transient_discovery_failure_keeps_processed_rtc_source_degraded(self):
        previous = PublishingTests().manifest()
        old = previous["observations"][0]
        old.update({
            "source_id": "sentinel-1-rtc",
            "scene_id": "rtc-processed-1",
            "id": "sentinel-1-rtc:rtc-processed-1",
            "processed_at": "2026-12-26T15:00:00Z",
            "processing_version": "darvaza-s1-rtc/0.1",
            "assets": [{"id": "rtc-cog", "role": "cog", "href": "rtc.tif", "media_type": "image/tiff"}],
        })
        previous["sources"][0].update({
            "id": "sentinel-1-rtc",
            "name": "Sentinel-1 RTC",
            "status": "healthy",
            "scene_count": 1,
            "last_successful_acquisition": "2026-12-26T14:00:00Z",
        })
        current = PublishingTests().manifest()
        current["sources"][0].update({
            "id": "sentinel-1-rtc",
            "name": "Sentinel-1 RTC",
            "status": "failing",
            "scene_count": 0,
            "last_successful_acquisition": None,
        })
        current["observations"] = []
        result = merge(previous, current)
        source = result["manifest"]["sources"][0]
        self.assertEqual(source["status"], "degraded")
        self.assertEqual(source["scene_count"], 1)
        self.assertEqual(source["last_successful_acquisition"], "2026-12-26T14:00:00Z")

    def test_preserves_candidate_and_quality_rejection_history(self):
        previous = PublishingTests().manifest()
        previous["time_series"]["crater_segmentation"] = {
            "status": "exploratory_candidates_not_verified",
            "candidate_scenes": [{"scene_id": "S2-accepted", "acquired_at": "2026-11-01T00:00:00Z"}],
            "quality_rejections": [{"scene_id": "S2-rejected", "acquired_at": "2026-10-01T00:00:00Z", "processing_version": "sentinel2-candidate/0.2"}],
        }
        current = PublishingTests().manifest()
        current["time_series"]["crater_segmentation"] = {
            "status": "exploratory_candidates_not_verified",
            "candidate_scenes": [{"scene_id": "S2-new", "acquired_at": "2026-11-15T00:00:00Z"}],
            "quality_rejections": [],
        }
        result = merge(previous, current)
        series = result["manifest"]["time_series"]["crater_segmentation"]
        self.assertEqual({x["scene_id"] for x in series["candidate_scenes"]}, {"S2-accepted", "S2-new"})
        self.assertEqual([x["scene_id"] for x in series["quality_rejections"]], ["S2-rejected"])
        self.assertEqual(series["scenes_processed"], 2)
        self.assertEqual(series["quality_rejected_count"], 1)

    def test_recognizes_sentinel1_rtc_as_processed(self):
        observation = {
            "processed_at": "2026-11-18T08:40:00Z",
            "processing_version": "darvaza-s1-rtc/0.1",
        }
        self.assertTrue(is_processed(observation))

    def test_retains_processed_scene_missing_from_new_catalogue(self):
        previous = PublishingTests().manifest()
        old = previous["observations"][0]
        old["processed_at"] = "2026-11-17T19:59:00Z"
        old["processing_version"] = "landsat-environmental/0.2"
        old["assets"] = [
            {"id": "scene-1-preview", "role": "preview", "href": "assets/p.png", "media_type": "image/png"}
        ]
        current = PublishingTests().manifest()
        current["observations"] = []
        result = merge(previous, current)
        self.assertEqual(result["appended_historical_observations"], 1)
        self.assertEqual(current["observations"][0]["scene_id"], "scene-1")

    def test_retains_historical_unprocessed_catalogue_observations(self):
        previous = PublishingTests().manifest()
        old = previous["observations"][0]
        old["processed_at"] = None
        old["processing_version"] = "catalogue-discovery/0.1"
        old["assets"] = [
            {"id": "old-scene-thumbnail", "role": "thumbnail", "href": "thumb.jpg", "media_type": "image/jpeg"}
        ]
        current = PublishingTests().manifest()
        current["observations"] = []
        result = merge(previous, current)
        self.assertEqual(result["appended_historical_observations"], 1)
        self.assertEqual(current["observations"][0]["scene_id"], old["scene_id"])
        self.assertEqual(current["observations"][0]["assets"][0]["href"], "thumb.jpg")

    def test_retains_historical_firms_csv_observations(self):
        previous = PublishingTests().manifest()
        old = previous["observations"][0]
        old.update({
            "source_id": "landsat-c2-l2",
            "scene_id": "VIIRS_NOAA20_SP-2020-01-01",
            "id": "landsat-c2-l2:VIIRS_NOAA20_SP-2020-01-01",
            "processed_at": None,
            "processing_version": "firms-discovery/0.1",
            "assets": [{"id": "firms-day", "role": "metadata", "href": "assets/firms/2020-01-01.csv", "media_type": "text/csv"}],
        })
        current = PublishingTests().manifest()
        current["observations"] = []
        result = merge(previous, current)
        self.assertEqual(result["appended_historical_observations"], 1)
        self.assertEqual(current["observations"][0]["assets"][0]["href"], "assets/firms/2020-01-01.csv")




class MetadataOnlyDownloadTests(unittest.TestCase):
    def test_snapshot_download_excludes_large_raster_assets(self):
        from unittest.mock import patch
        from download_hf_dataset import download_metadata_snapshot
        with tempfile.TemporaryDirectory() as folder:
            with patch("download_hf_dataset.snapshot_download") as mocked:
                download_metadata_snapshot(Path(folder), "drake31/darvaza-watch-data", "test-token")
        kwargs = mocked.call_args.kwargs
        self.assertEqual(kwargs["allow_patterns"], ["manifest.json", "geography/assets/turkmenistan-waterways.geojson"])
        self.assertEqual(kwargs["repo_type"], "dataset")


if __name__ == "__main__":
    unittest.main()
