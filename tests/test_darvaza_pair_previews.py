from __future__ import annotations

import calendar
import json
import tempfile
import unittest
from pathlib import Path

from scripts.analyze_firms import _make_fire_pairs
from scripts.publish_darvaza_raster_pairs import publish
from scripts.process_darvaza_raster_pairs import matched_sentinel1_year_pairs
from scripts.validate_module_backups import has_static_dem_comparison


class DarvazaPairPreviewTests(unittest.TestCase):
    def test_static_dem_comparison_is_valid_temporal_elevation_fallback(self):
        report = {
            "backups": [{
                "status": "downloaded_and_processed",
                "comparison": {
                    "status": "comparison_only_vertical_datum_and_surface_semantics_must_be_reviewed",
                    "overlap_pixels": 1200,
                },
            }],
        }
        self.assertTrue(has_static_dem_comparison(report))

    def test_static_dem_comparison_rejects_insufficient_or_unreviewable_overlap(self):
        too_small = {
            "backups": [{
                "status": "downloaded_and_processed",
                "comparison": {
                    "status": "comparison_only_vertical_datum_and_surface_semantics_must_be_reviewed",
                    "overlap_pixels": 99,
                },
            }],
        }
        wrong_semantics = {
            "backups": [{
                "status": "downloaded_and_processed",
                "comparison": {"status": "not_comparable", "overlap_pixels": 500},
            }],
        }
        self.assertFalse(has_static_dem_comparison(too_small))
        self.assertFalse(has_static_dem_comparison(wrong_semantics))

    def test_sentinel1_year_matcher_handles_repeat_orbit_calendar_drift(self):
        scenes = [
            {"scene_id": "s1-2020", "acquired_at": "2020-02-20T02:10:00Z"},
            {"scene_id": "s1-2021", "acquired_at": "2021-02-18T02:12:00Z"},
            {"scene_id": "s1-2022", "acquired_at": "2022-02-19T14:03:00Z"},
        ]
        pairs = matched_sentinel1_year_pairs(scenes)
        self.assertEqual(
            [(before["scene_id"], after["scene_id"]) for before, after in pairs],
            [("s1-2020", "s1-2021")],
        )

    def test_sentinel1_year_matcher_rejects_different_season_and_time(self):
        scenes = [
            {"scene_id": "s1-2020", "acquired_at": "2020-02-20T02:10:00Z"},
            {"scene_id": "s1-2021", "acquired_at": "2021-07-20T14:10:00Z"},
        ]
        self.assertEqual(matched_sentinel1_year_pairs(scenes), [])

    def test_publisher_handles_raster_triplets_and_delta_only_context_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            target = root / "assets"
            source.mkdir()
            for name in ("raster.tif", "raster_delta.png", "before.png", "after.png", "moisture.png"):
                (source / name).write_bytes(b"test-image-or-raster")
            manifest_path = root / "manifest.json"
            report_path = root / "report.json"
            manifest_path.write_text(json.dumps({"observations": []}), encoding="utf-8")
            report_path.write_text(json.dumps({
                "pair_count": 2,
                "skipped": [],
                "pairs": [
                    {
                        "id": "raster-pair",
                        "files": {"delta": "raster.tif"},
                        "preview": "raster_delta.png",
                        "before_preview": "before.png",
                        "after_preview": "after.png",
                    },
                    {
                        "id": "moisture-pair",
                        "files": {},
                        "preview": "moisture.png",
                    },
                ],
            }), encoding="utf-8")
            result = publish(manifest_path, report_path, source, target, "assets/darvaza-change")
            self.assertEqual(result["published_pairs"], 2)
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            raster = next(row for row in payload["change_products"] if row["id"] == "raster-pair")
            moisture = next(row for row in payload["change_products"] if row["id"] == "moisture-pair")
            self.assertTrue(all(raster["assets"].get(key) for key in
                                ("before_preview", "after_preview", "delta_preview")))
            self.assertTrue(moisture["assets"].get("delta_preview"))
            self.assertNotIn("before_preview", moisture["assets"])
            self.assertNotIn("after_preview", moisture["assets"])

    def test_firms_annual_pairs_publish_before_after_and_delta_previews(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            covered = set()
            for year in (2024, 2025):
                covered.update(
                    f"{year}-01-{day:02d}"
                    for day in range(1, calendar.monthrange(year, 1)[1] + 1)
                )
            rows = [
                {"source_id": "viirs-375m", "date": "2024-01-05", "time": "1200",
                 "latitude": 40.2525, "longitude": 58.4397},
                {"source_id": "viirs-375m", "date": "2025-01-05", "time": "1200",
                 "latitude": 40.2525, "longitude": 58.4397},
            ]
            manifest = {"aoi": {"center": {"lat": 40.2525, "lon": 58.4397}}}
            pairs = _make_fire_pairs(rows, {"viirs-375m": covered}, manifest, root)
            annual = next(pair for pair in pairs
                          if pair["comparison_window"] == "month_same_month_across_years")
            for role in ("before_preview", "after_preview", "delta_preview"):
                path = root / annual["assets"][role]
                self.assertTrue(path.is_file(), f"missing {role}: {path}")


if __name__ == "__main__":
    unittest.main()
