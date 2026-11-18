"""Tests for FIRMS hotspot analysis semantics."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from analyze_firms import analyse, confidence_class, haversine_km

class FirmsAnalysisTests(unittest.TestCase):
    def test_confidence_classes(self):
        self.assertEqual(confidence_class("high"), "high")
        self.assertEqual(confidence_class("nominal"), "nominal")
        self.assertEqual(confidence_class("35"), "low")

    def test_haversine_zero_distance(self):
        self.assertAlmostEqual(haversine_km(40.0, 58.0, 40.0, 58.0), 0.0, places=6)

    def test_no_detection_is_not_a_temperature_estimate(self):
        manifest={"aoi":{"center":{"lat":40.252,"lon":58.439},"bbox":[58.40,40.22,58.48,40.28]},
                  "observations":[],"time_series":{}}
        result=analyse(manifest,Path("."))
        self.assertEqual(result["total_detections"],0)
        self.assertIsNone(result["temperature_estimate_c"])
        self.assertEqual(result["status"],"no_detections_in_queried_period")

if __name__=="__main__": unittest.main()
