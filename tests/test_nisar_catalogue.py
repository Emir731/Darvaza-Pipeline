import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from nisar_catalogue import parse_scene_name, pair_repeat_passes


class NisarCatalogueTests(unittest.TestCase):
    def test_parse_scene_name(self):
        parsed = parse_scene_name("NISAR_L2_PR_GCOV_A_012_ASCENDING_003_A_20260101T010203_X")
        self.assertEqual(parsed["date"], "2026-01-01")
        self.assertEqual(parsed["track"], "012")

    def test_pair_only_matching_geometry(self):
        rows = [
            {"sceneName": "NISAR_L2_PR_GCOV_A_012_ASCENDING_003_A_20260101T010203_X"},
            {"sceneName": "NISAR_L2_PR_GCOV_A_012_ASCENDING_003_A_20260113T010203_X"},
            {"sceneName": "NISAR_L2_PR_GCOV_A_013_ASCENDING_003_A_20260125T010203_X"},
        ]
        pairs = pair_repeat_passes(rows)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["before"]["date"], "2026-01-01")
        self.assertEqual(pairs[0]["after"]["date"], "2026-01-13")
        self.assertEqual(pairs[0]["processing_status"], "not_processed")

    def test_invalid_scene_name_ignored(self):
        self.assertIsNone(parse_scene_name("not a NISAR product"))


if __name__ == "__main__":
    unittest.main()
