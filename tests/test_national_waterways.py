import unittest

from scripts.build_national_waterways import to_feature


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


if __name__ == "__main__":
    unittest.main()
