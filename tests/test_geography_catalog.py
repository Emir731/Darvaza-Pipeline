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
                "display_note": (
                    "1,296 elevation points on a 36 × 36 grid; 24–37 km apart; not a 90 m-resolution surface"
                    if module_id == "elevation-3d" else
                    "five cities: Ashgabat, Turkmenbashi, Dashoguz, Mary and Turkmenabat; 1991–2020 reference climatology; not official station normals; at least 20 qualifying years; complete daily precipitation totals"
                    if module_id == "climate" else
                    "Esri World Hillshade is not a numeric DEM; Copernicus DEM GLO-30 raster processing is not integrated; coarse sampled slope summary is not a 90 m slope map"
                    if module_id == "topography" else "Test method note"
                ),
                "status": "planned",
                "datasets": [{
                    "name": "Esri World Hillshade" if module_id == "topography" else "Test dataset",
                    "provider": "Esri" if module_id == "topography" else "Test provider",
                    "resolution": "Multi-source visualisation" if module_id == "topography" else "Documented resolution",
                    "temporal_coverage": "Service composite" if module_id == "topography" else "Test period",
                    "url": "https://services.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade/MapServer" if module_id == "topography" else "https://example.org/dataset",
                    "license": "Esri service terms" if module_id == "topography" else "Test licence",
                    "limitations": "Rendered hillshade only" if module_id == "topography" else "Test limitation"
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

    def test_boundary_asset_path_must_be_safe_and_present(self):
        data = sample_catalog()
        topography = next(item for item in data["modules"] if item["id"] == "topography")
        topography["boundary_asset_path"] = "../outside.geojson"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "unsafe boundary asset path"):
                validate(self.write_catalog(data, folder))
        topography["boundary_asset_path"] = "geography/assets/missing.geojson"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "missing boundary asset"):
                validate(self.write_catalog(data, folder))

    def test_analysis_asset_path_must_be_safe_and_present(self):
        data = sample_catalog()
        desertification = next(item for item in data["modules"] if item["id"] == "desertification")
        desertification["analysis_asset_path"] = "../outside.json"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "unsafe analysis asset path"):
                validate(self.write_catalog(data, folder))
        desertification["analysis_asset_path"] = "geography/assets/missing.json"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "missing analysis asset"):
                validate(self.write_catalog(data, folder))

    def test_catalog_rejects_non_https_sources(self):
        data = sample_catalog()
        data["modules"][0]["datasets"][0]["url"] = "http://example.org/dataset"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate(self.write_catalog(data, folder))


    def test_every_dataset_requires_temporal_coverage_and_every_module_requires_display_note(self):
        data = sample_catalog()
        data["modules"][0]["datasets"][0].pop("temporal_coverage")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "temporal_coverage"):
                validate(self.write_catalog(data, folder))
        data = sample_catalog()
        data["modules"][0].pop("display_note")
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "display_note"):
                validate(self.write_catalog(data, folder))

    def test_elevation_metadata_rejects_stale_sampling_claims(self):
        data = sample_catalog()
        elevation = next(item for item in data["modules"] if item["id"] == "elevation-3d")
        elevation["display_note"] = "Interactive 100-point preview using a 90 m DEM."
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "current mesh provenance"):
                validate(self.write_catalog(data, folder))

    def test_topography_rejects_an_unconnected_copernicus_dem_as_the_live_layer(self):
        data = sample_catalog()
        topography = next(item for item in data["modules"] if item["id"] == "topography")
        topography["datasets"][0]["name"] = "Copernicus DEM GLO-30"
        topography["datasets"][0]["provider"] = "Copernicus"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "actual Esri World Hillshade"):
                validate(self.write_catalog(data, folder))

    def test_climate_metadata_requires_the_published_reference_normals_caveats(self):
        data = sample_catalog()
        climate = next(item for item in data["modules"] if item["id"] == "climate")
        climate["display_note"] = "five cities: Ashgabat, Turkmenbashi, Dashoguz, Mary and Turkmenabat"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "1991–2020 reference climatology"):
                validate(self.write_catalog(data, folder))

    def test_climate_metadata_requires_all_five_city_names(self):
        data = sample_catalog()
        climate = next(item for item in data["modules"] if item["id"] == "climate")
        climate["display_note"] = "ERA5-Land climate series for Ashgabat only."
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "five-city coverage"):
                validate(self.write_catalog(data, folder))



if __name__ == "__main__":
    unittest.main()
