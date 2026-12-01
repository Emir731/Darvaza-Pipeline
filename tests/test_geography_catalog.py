import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_geography_catalog import EXPECTED_IDS, validate


class GeographyCatalogTests(unittest.TestCase):
    def test_public_catalog_contains_exactly_twelve_modules(self):
        path = Path(__file__).resolve().parents[1] / "geography" / "catalog.json"
        data = validate(path)
        self.assertEqual(len(data["modules"]), 12)
        self.assertEqual({item["id"] for item in data["modules"]}, EXPECTED_IDS)

    def test_catalog_requires_explicit_scientific_limitations(self):
        path = Path(__file__).resolve().parents[1] / "geography" / "catalog.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["modules"][0]["datasets"][0].pop("limitations")
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "catalog.json"
            candidate.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                validate(candidate)


if __name__ == "__main__":
    unittest.main()
