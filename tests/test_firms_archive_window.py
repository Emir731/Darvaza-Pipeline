"""Keep NASA FIRMS archive requests within the documented API transaction budget."""
import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch

from scripts.discover_scenes import cap_firms_archive_start, firms_get


class FirmsArchiveWindowTests(unittest.TestCase):
    def test_full_archive_is_bounded_to_latest_90_available_days(self):
        available_start = date(2000, 1, 1)
        available_end = date(2026, 12, 4)
        actual = cap_firms_archive_start(available_start, available_end)
        self.assertEqual(actual, available_end - timedelta(days=89))

    def test_firms_error_message_redacts_map_key(self):
        response = Mock(status_code=400, text="invalid key secret-value")
        with patch("scripts.discover_scenes.SESSION.get", return_value=response):
            with self.assertRaises(RuntimeError) as caught:
                firms_get("https://example.test/api", "secret-value")
        self.assertIn("invalid key [REDACTED]", str(caught.exception))
        self.assertNotIn("secret-value", str(caught.exception))

    def test_archive_shorter_than_budget_is_not_padded_or_shifted(self):
        available_start = date(2025, 11, 15)
        available_end = date(2025, 12, 4)
        self.assertEqual(cap_firms_archive_start(available_start, available_end), available_start)


if __name__ == "__main__":
    unittest.main()
