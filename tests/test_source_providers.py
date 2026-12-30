import unittest
from scripts.check_source_providers import classify_status, collect_sources
from scripts.discover_scenes import classify_firms_source

class ProviderHealthTests(unittest.TestCase):
    def test_http_status_classification(self):
        self.assertEqual(classify_status(200), "reachable")
        self.assertEqual(classify_status(302), "reachable")
        self.assertEqual(classify_status(403), "restricted")
        self.assertEqual(classify_status(429), "rate_limited")
        self.assertEqual(classify_status(503), "unavailable")
        self.assertEqual(classify_status(404), "unavailable")

    def test_empty_modis_query_is_not_healthy(self):
        self.assertEqual(classify_firms_source(2, 0, 0), ("degraded", "partial"))

    def test_modis_with_observations_is_healthy(self):
        self.assertEqual(classify_firms_source(2, 0, 4), ("healthy", "success"))

    def test_modis_failed_queries_are_failing(self):
        self.assertEqual(classify_firms_source(0, 2, 0), ("failing", "failed"))

    def test_source_collection_includes_primary_backup_and_context(self):
        registry = {"modules": [{
            "id": "example",
            "primary": {"id": "P", "url": "https://example.org"},
            "backups": [{"id": "B", "url": "https://backup.example.org"}],
            "context_sources": [{"id": "C", "url": "https://context.example.org"}]
        }]}
        records = collect_sources(registry)
        self.assertEqual(len(records), 3)
        roles = {source["sources"][0]["role"] for source in records}
        self.assertEqual(roles, {"primary", "backup", "context_only"})

    def test_duplicate_urls_are_checked_once(self):
        registry = {"modules": [
            {"id": "a", "primary": {"id": "P1", "url": "https://example.org"}, "backups": [], "context_sources": []},
            {"id": "b", "primary": {"id": "P2", "url": "https://example.org"}, "backups": [], "context_sources": []}
        ]}
        records = collect_sources(registry)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(records[0]["sources"]), 2)

if __name__ == "__main__":
    unittest.main()
