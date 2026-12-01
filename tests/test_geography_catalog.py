import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_geography_catalog import EXPECTED_IDS, validate


def sample_catalog():
    return {
        "schema_version": "1.0.0",
        "modules": [
            {
                "id": module_id,
                "name": module_id,
                "summary": "Test module summary",
                "status": "planned",
                "datasets": [{
                    "name": "Test dataset",
                    "provider": "Test provider",
                    "resolution": "Documented resolution",
                    "url": "https://example.org/dataset",
                    "license": "Test licence",
                    "limitations": "Test limitation"
                }]
            }
            for module_id in sorted(EXPECTED_IDS)
        ]
    }


class GeographyCatalogTests(unittest.TestCase):
    def write_catalog(self, data, folder):
        path = Path(folder) / "catalog.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_public_catalog_contains_exactly_twelve_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            data = validate(self.write_catalog(sample_catalog(), folder))
        self.assertEqual(len(data["modules"]), 12)
        self.assertEqual({item["id"] for item in data["modules"]}, EXPECTED_IDS)

    def test_catalog_requires_explicit_scientific_limitations(self):
        data = sample_catalog()
        data["modules"][0]["datasets"][0].pop("limitations")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))


    def test_map_service_requires_https_and_wms_layer_name(self):
        data = sample_catalog()
        data["modules"][0]["url"] = "http://example.org/wms"
        data["modules"][0]["type"] = "wms"
        data["modules"][0]["layers"] = "SAMPLE"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))
        data["modules"][0]["url"] = "https://example.org/wms"
        data["modules"][0].pop("layers")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))


    def test_asset_path_must_be_safe_and_present(self):
        data = sample_catalog()
        data["modules"][0]["asset_path"] = "geography/assets/missing.geojson"
        data["modules"][0]["type"] = "geojson"
        data["modules"][0]["url"] = "https://example.org/missing.geojson"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))
        data["modules"][0]["asset_path"] = "../outside.geojson"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))

    def test_catalog_rejects_non_https_sources(self):
        data = sample_catalog()
        data["modules"][0]["datasets"][0]["url"] = "http://example.org/dataset"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))


if __name__ == "__main__":
    unittest.main()
