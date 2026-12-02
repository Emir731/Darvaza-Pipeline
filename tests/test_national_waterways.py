import unittest

from shapely.geometry import Polygon

from scripts.build_national_waterways import clip_feature, make_boundary_feature, reuse_published_extract, to_feature


class NationalWaterwaysTests(unittest.TestCase):
    def test_named_river_is_a_line_feature_with_attribution(self):
        item = {
            "type": "way",
            "id": 123,
            "tags": {"waterway": "river", "name": "Amu Darya"},
            "geometry": [
                {"lat": 39.0, "lon": 61.0},
                {"lat": 39.1, "lon": 61.2},
            ],
        }
        feature = to_feature(item)
        self.assertEqual(feature["geometry"]["type"], "LineString")
        self.assertEqual(feature["geometry"]["coordinates"][0], [61.0, 39.0])
        self.assertEqual(feature["properties"]["name"], "Amu Darya")
        self.assertEqual(feature["properties"]["license"], "ODbL")

    def test_closed_reservoir_way_becomes_polygon(self):
        item = {
            "type": "way",
            "id": 456,
            "tags": {"landuse": "reservoir"},
            "geometry": [
                {"lat": 39.0, "lon": 61.0},
                {"lat": 39.0, "lon": 61.1},
                {"lat": 39.1, "lon": 61.1},
                {"lat": 39.0, "lon": 61.0},
            ],
        }
        feature = to_feature(item)
        self.assertEqual(feature["geometry"]["type"], "Polygon")

    def test_incomplete_geometry_is_ignored(self):
        self.assertIsNone(to_feature({"id": 1, "geometry": [{"lat": 1, "lon": 2}]}))

    def test_published_boundary_preserves_source_metadata_and_geometry(self):
        boundary = Polygon([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
        feature = make_boundary_feature(boundary, {"provider": "geoBoundaries", "license": "CC BY 4.0"})
        self.assertEqual(feature["type"], "Feature")
        self.assertEqual(feature["properties"]["provider"], "geoBoundaries")
        self.assertEqual(feature["properties"]["boundary_view"], "administrative reference")
        self.assertIn("not legal", feature["properties"]["limitations"])
        self.assertEqual(feature["geometry"]["type"], "Polygon")

    def test_published_extract_fallback_reclips_and_preserves_original_retrieval_time(self):
        boundary = Polygon([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
        payload = {
            "type": "FeatureCollection",
            "metadata": {"retrieved_at": "2026-11-30T12:00:00Z", "license": "Open Database License (ODbL)"},
            "features": [{
                "type": "Feature", "id": "way/7", "properties": {"name": "Cross-border river"},
                "geometry": {"type": "LineString", "coordinates": [[-1, 0.5], [2, 0.5]]},
            }],
        }
        result = reuse_published_extract(payload, boundary, {"provider": "geoBoundaries"}, ["Overpass HTTP 504"])
        self.assertEqual(result["metadata"]["source_data_retrieved_at"], "2026-11-30T12:00:00Z")
        self.assertEqual(result["metadata"]["fallback_source"], "Previously published Hugging Face OSM extract; Overpass unavailable")
        self.assertEqual(result["metadata"]["feature_count"], 1)
        self.assertEqual(result["features"][0]["geometry"]["coordinates"][0], (0.0, 0.5))
        self.assertEqual(result["features"][0]["geometry"]["coordinates"][-1], (1.0, 0.5))
        self.assertEqual(result["metadata"]["overpass_errors"], ["Overpass HTTP 504"])

    def test_feature_outside_country_boundary_is_excluded(self):
        feature = {
            "type": "Feature",
            "id": "way/1",
            "properties": {},
            "geometry": {"type": "LineString", "coordinates": [[10, 10], [11, 11]]},
        }
        boundary = Polygon([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
        self.assertEqual(clip_feature(feature, boundary), [])

    def test_cross_border_feature_is_clipped_to_country_polygon(self):
        feature = {
            "type": "Feature",
            "id": "way/2",
            "properties": {"name": "Test river"},
            "geometry": {"type": "LineString", "coordinates": [[-1, 0.5], [2, 0.5]]},
        }
        boundary = Polygon([(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
        clipped = clip_feature(feature, boundary)
        self.assertEqual(len(clipped), 1)
        self.assertEqual(clipped[0]["geometry"]["coordinates"][0], (0.0, 0.5))
        self.assertEqual(clipped[0]["geometry"]["coordinates"][-1], (1.0, 0.5))


if __name__ == "__main__":
    unittest.main()
