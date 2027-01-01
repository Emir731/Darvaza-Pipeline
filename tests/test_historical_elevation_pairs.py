import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from process_historical_elevation_pairs import match_points


class RepeatTrackMatchingTests(unittest.TestCase):
    def test_matches_nearby_points_one_to_one(self):
        before = [{"x": 0.0, "y": 0.0}, {"x": 100.0, "y": 0.0}]
        after = [{"x": 4.0, "y": 0.0}, {"x": 104.0, "y": 0.0}]
        matches = match_points(before, after)
        self.assertEqual(len(matches), 2)
        self.assertEqual({row[1] for row in matches}, {0, 1})
        self.assertTrue(all(row[2] <= 60.0 for row in matches))

    def test_rejects_non_overlapping_tracks(self):
        before = [{"x": 0.0, "y": 0.0}]
        after = [{"x": 500.0, "y": 500.0}]
        self.assertEqual(match_points(before, after), [])

    def test_does_not_reuse_one_after_segment(self):
        before = [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 0.0}]
        after = [{"x": 0.2, "y": 0.0}]
        matches = match_points(before, after)
        self.assertEqual(len(matches), 1)
        self.assertEqual(len({row[1] for row in matches}), 1)


if __name__ == "__main__":
    unittest.main()
