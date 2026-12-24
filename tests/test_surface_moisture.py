import unittest

from scripts.process_surface_moisture import VARIABLES, validate_payload


class SurfaceMoistureValidationTests(unittest.TestCase):
    def payload(self):
        times = [f"2026-01-01T{i:02d}:00" for i in range(24)] * 5
        # Keep timestamps unique and chronological for the validator.
        from datetime import datetime, timedelta
        start = datetime(2026, 1, 1)
        times = [(start + timedelta(hours=i)).isoformat() for i in range(120)]
        hourly = {"time": times}
        for variable in VARIABLES:
            hourly[variable] = [0.2 + (i % 10) / 100 for i in range(120)]
        return {"hourly": hourly}

    def test_accepts_complete_four_layer_series(self):
        result = validate_payload(self.payload())
        self.assertEqual(result["hour_count"], 120)
        self.assertEqual(set(result["variables"]), set(VARIABLES))

    def test_rejects_missing_depth_layer(self):
        payload = self.payload()
        del payload["hourly"][VARIABLES[0]]
        with self.assertRaises(RuntimeError):
            validate_payload(payload)

    def test_rejects_out_of_range_values(self):
        payload = self.payload()
        payload["hourly"][VARIABLES[0]][0] = 1.2
        with self.assertRaises(RuntimeError):
            validate_payload(payload)

    def test_rejects_duplicate_timestamps(self):
        payload = self.payload()
        payload["hourly"]["time"][1] = payload["hourly"]["time"][0]
        with self.assertRaises(RuntimeError):
            validate_payload(payload)


if __name__ == "__main__":
    unittest.main()
