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
            "context_sources": [], "backup_policy": "Independent cross-check only.", "quality_gate": "Check QA and dates", "scientific_limitations": "Not interchangeable without alignment.", "source_strategy": {"primary_source_id": mid + "_P", "primary_source_class": "satellite_observation_or_derived_product", "rationale": "Primary source rationale", "supporting_source_ids": [mid + "_B"], "fusion_mode": "cross_sensor_validation_only", "fusion_gate": "Align date and grid", "automatic_primary_failover": False, "preserve_source_specific_outputs": True}
        })
    return {
        "schema_version": "1.0.0",
        "policy": {k: "Required policy" for k in ("principle", "fallback", "disagreement", "missing_data")},
        "modules": modules,
        "automation_status": {"registry": "implemented_in_this_change", "validation": "implemented_in_this_change", "scheduled_provider_health": "not_implemented", "cross_sensor_raster_ingestion": "not_implemented", "automatic_fusion": "not_implemented", "sensor_hierarchy": "implemented_in_registry", "note": "Fixture for validator tests"}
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
        self.assertTrue(all("source_strategy" in module for module in result["modules"]))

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
        data["modules"][0]["source_strategy"]["supporting_source_ids"] = []
        with self.assertRaisesRegex(ValueError, "has no compatible backup"):
            self.run_validate(data)

    def test_rejects_unknown_supporting_source(self):
        data = fixture()
        data["modules"][0]["source_strategy"]["supporting_source_ids"] = ["NOT_REGISTERED"]
        with self.assertRaisesRegex(ValueError, "unknown or duplicate"):
            self.run_validate(data)

    def test_rejects_automatic_primary_failover(self):
        data = fixture()
        data["modules"][0]["source_strategy"]["automatic_primary_failover"] = True
        with self.assertRaisesRegex(ValueError, "silent primary-source failover"):
            self.run_validate(data)

    def test_rejects_unsafe_fusion_mode(self):
        data = fixture()
        data["modules"][0]["source_strategy"]["fusion_mode"] = "average_everything"
        with self.assertRaisesRegex(ValueError, "scientifically safe fusion_mode"):
            self.run_validate(data)

if __name__ == "__main__":
    unittest.main()
