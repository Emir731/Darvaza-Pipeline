"""Unit tests for Sentinel-1 RTC backscatter helpers."""
import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from process_sentinel1_rtc import power_to_db

class Sentinel1RtcTests(unittest.TestCase):
    def test_linear_power_converts_to_decibels(self):
        values, valid = power_to_db(np.array([1.0, 10.0, 0.1], dtype=np.float32))
        np.testing.assert_allclose(values, [0.0, 10.0, -10.0], atol=1e-5)
        self.assertTrue(valid.all())

    def test_zero_and_negative_power_are_invalid(self):
        values, valid = power_to_db(np.array([0.0, -1.0, 1.0], dtype=np.float32))
        self.assertEqual(valid.tolist(), [False, False, True])
        self.assertTrue(np.isnan(values[:2]).all())
        self.assertEqual(float(values[2]), 0.0)

if __name__ == "__main__":
    unittest.main()
