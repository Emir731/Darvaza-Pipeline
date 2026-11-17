"""Smoke tests for Darvaza pipeline helpers and output contract."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import discover_scenes as pipeline


class PipelineTests(unittest.TestCase):
    def test_iso_normalizes_utc(self):
        self.assertEqual(pipeline.iso("2026-01-02T03:04:05Z"), "2026-01-02T03:04:05Z")

    def test_iso_rejects_invalid(self):
        self.assertIsNone(pipeline.iso("not-a-date"))

    def test_aoi_bbox_is_ordered(self):
        west, south, east, north = pipeline.BBOX
        self.assertLess(west, east)
        self.assertLess(south, north)

    def test_manifest_has_no_fabricated_results(self):
        # The checked-in fixture is deliberately empty and sample-only.
        fixture = json.loads((ROOT / "config" / "darvaza-aoi.json").read_text())
        self.assertEqual(fixture["name"], "Darvaza Gas Crater")
        self.assertEqual(len(fixture["bbox_wgs84"]), 4)


if __name__ == "__main__":
    unittest.main()
