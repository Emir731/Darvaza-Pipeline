import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_geography_catalog import EXPECTED_IDS, validate, validate_modis_samples


def sample_catalog():
    return {
        "schema_version": "1.0.0",
        "modules": [
            {
                "id": module_id,
                "name": module_id,
                "summary": "Test module summary",
                "display_note": (
                    "720 × 540 country-clipped Copernicus DEM mesh with roughly 1.65 km spacing; not a 30 m display; vertical display scale is 8×"
                    if module_id == "elevation-3d" else
                    "five cities: Ashgabat, Turkmenbashi, Dashoguz, Mary and Turkmenabat; 1991–2020 reference climatology; not official station normals; at least 80% valid daily values; complete months; at least 330 valid temperature days; complete precipitation years"
                    if module_id == "climate" else
                    "MODLAND QA-good (00); VI usefulness 0–1; five fixed city-centred 4 km × 4 km windows"
                    if module_id == "desertification" else
                    "Esri World Hillshade is not a numeric DEM; Copernicus DEM raster processing is not part of this hillshade layer; it is not a 30 m display or a 30 m slope map."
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


def sample_modis_asset():
    quality_rule = "MODLAND QA bits 0–1 = 00 (good); VI usefulness bits 2–5 = 0 or 1; NDVI scaled by 0.0001"
    sites = []
    for name in ("Ashgabat", "Turkmenbashi", "Dashoguz", "Mary", "Turkmenabat"):
        samples = [{
            "year": year,
            "valid_pixel_count": 1,
            "good_qa_pixel_count": 1,
            "total_pixel_count": 1,
            "mean_ndvi": 0.4,
            "median_ndvi": 0.4,
            "quality_rule": quality_rule,
        } for year in range(2016, 2026)]
        sites.append({
            "name": name,
            "window_km_above_below": 2,
            "window_km_left_right": 2,
            "samples": samples,
            "valid_year_count": 10,
        })
    return {
        "schema_version": "1.0.0",
        "product": "MOD13Q1",
        "period": "2016-2025",
        "sampling_method": "Season-matched 4 km × 4 km city windows",
        "sites": sites,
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


    def test_manifest_map_layer_type_is_supported(self):
        data = sample_catalog()
        darvaza = next(item for item in data["modules"] if item["id"] == "darvaza")
        darvaza["type"] = "manifest"
        darvaza["url"] = "https://huggingface.co/datasets/drake31/darvaza-watch-data/resolve/main/manifest.json"
        with tempfile.TemporaryDirectory() as folder:
            validated = validate(self.write_catalog(data, folder))
        self.assertEqual(next(item for item in validated["modules"] if item["id"] == "darvaza")["type"], "manifest")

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
            with self.assertRaisesRegex(ValueError, "current Copernicus mesh provenance"):
                validate(self.write_catalog(data, folder))

    def test_topography_accepts_published_copernicus_dem_and_rejects_wrong_source(self):
        data = sample_catalog()
        topography = next(item for item in data["modules"] if item["id"] == "topography")
        topography["type"] = "dem"
        topography["datasets"][0].update({
            "name": "Copernicus DEM GLO-30 public COG",
            "provider": "ESA / Copernicus",
            "url": "https://copernicus-dem-30m.s3.amazonaws.com/readme.html",
        })
        topography["display_note"] = (
            "The published national overview mesh is 720 × 540; "
            "GLO-90 only where GLO-30 coverage is missing; not a 30 m national display."
        )
        with tempfile.TemporaryDirectory() as folder:
            validate(self.write_catalog(data, folder))
        topography["datasets"][0]["url"] = "https://example.org/not-copernicus"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "public Copernicus GLO-30 source"):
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


    def test_desertification_metadata_requires_exact_modis_qa_and_window_method(self):
        data = sample_catalog()
        desertification = next(item for item in data["modules"] if item["id"] == "desertification")
        desertification["display_note"] = "VI quality class 0 only; 2 km × 2 km"
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "actual MODIS sample method"):
                validate(self.write_catalog(data, folder))

    def test_modis_asset_requires_five_sites_and_eight_quality_years(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modis.json"
            path.write_text(json.dumps(sample_modis_asset()), encoding="utf-8")
            result = validate_modis_samples(path)
            self.assertEqual(len(result["sites"]), 5)
            eight_years = sample_modis_asset()
            eight_years["sites"][0]["samples"] = eight_years["sites"][0]["samples"][:8]
            eight_years["sites"][0]["valid_year_count"] = 8
            path.write_text(json.dumps(eight_years), encoding="utf-8")
            validate_modis_samples(path)
            bad = sample_modis_asset()
            site = bad["sites"][0]
            for sample in site["samples"][-3:]:
                sample.update({"valid_pixel_count": 0, "mean_ndvi": None, "median_ndvi": None})
            site["valid_year_count"] = 7
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "minimum is 8"):
                validate_modis_samples(path)

    def test_modis_asset_rejects_wrong_window_and_mismatched_pixel_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modis.json"
            bad = sample_modis_asset()
            bad["sites"][0]["window_km_left_right"] = 1
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "2 km in each direction"):
                validate_modis_samples(path)
            bad = sample_modis_asset()
            bad["sites"][0]["samples"][0]["good_qa_pixel_count"] = 0
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "valid ≤ good QA ≤ total"):
                validate_modis_samples(path)


    def test_modis_asset_accepts_valid_negative_ndvi_and_rejects_out_of_range_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "modis.json"
            data = sample_modis_asset()
            data["sites"][0]["samples"][0]["mean_ndvi"] = -0.15
            data["sites"][0]["samples"][0]["median_ndvi"] = -0.15
            path.write_text(json.dumps(data), encoding="utf-8")
            validate_modis_samples(path)
            data["sites"][0]["samples"][0]["mean_ndvi"] = -0.21
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "valid scaled range -0.2–1.0"):
                validate_modis_samples(path)
