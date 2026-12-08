import json
import tempfile
import unittest
from pathlib import Path
from scripts.validate_source_registry import EXPECTED, validate

def fixture():
    modules = []
    for mid in sorted(EXPECTED):
        modules.append({
            "id": mid, "measurement_group": "same-variable",
            "primary": {"id": mid + "_P", "name": "Primary", "provider": "A", "resolution": "10 m", "url": "https://example.org/a", "role": "primary", "measurement_group": "same-variable", "automatic_substitution": False, "integration_status": "connected_primary_layer"},
            "backups": [{"id": mid + "_B", "name": "Backup", "provider": "B", "resolution": "20 m", "url": "https://example.org/b", "role": "backup", "measurement_group": "same-variable", "automatic_substitution": False, "integration_status": "candidate_not_yet_ingested_as_module_product"}],
            "context_sources": [], "backup_policy": "Independent cross-check only.", "quality_gate": "Check QA and dates", "scientific_limitations": "Not interchangeable without alignment."
        })
    return {
        "schema_version": "1.0.0",
        "policy": {k: "Required policy" for k in ("principle", "fallback", "disagreement", "missing_data")},
        "modules": modules,
        "automation_status": {"registry": "implemented_in_this_change", "validation": "implemented_in_this_change", "scheduled_provider_health": "not_implemented", "cross_sensor_raster_ingestion": "not_implemented", "automatic_fusion": "not_implemented", "note": "Fixture for validator tests"}
    }

class SourceRegistryTests(unittest.TestCase):
    def run_validate(self, data):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "registry.json"
            p.write_text(json.dumps(data), encoding="utf-8")
            return validate(p)

    def test_exact_twelve_modules_and_source_records(self):
        result = self.run_validate(fixture())
        self.assertEqual(len(result["modules"]), 12)

    def test_rejects_incompatible_backup_measurement(self):
        data = fixture()
        data["modules"][0]["backups"][0]["measurement_group"] = "different-variable"
        with self.assertRaisesRegex(ValueError, "not compatible"):
            self.run_validate(data)

    def test_rejects_silent_substitution(self):
        data = fixture()
        data["modules"][0]["backups"][0]["automatic_substitution"] = True
        with self.assertRaisesRegex(ValueError, "prohibit silent"):
            self.run_validate(data)

    def test_rejects_http_source(self):
        data = fixture()
        data["modules"][0]["primary"]["url"] = "http://example.org"
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            self.run_validate(data)

    def test_rejects_missing_backup(self):
        data = fixture()
        data["modules"][0]["backups"] = []
        with self.assertRaisesRegex(ValueError, "has no compatible backup"):
            self.run_validate(data)

if __name__ == "__main__":
    unittest.main()
