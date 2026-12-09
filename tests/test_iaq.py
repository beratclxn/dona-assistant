"""Unit tests for BME680IAQProcessor calibration, IAQ scoring, and smoke detection."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.sensors.iaq import BME680IAQProcessor, make_reading


class TestBME680IAQProcessor(unittest.TestCase):
    def test_calibration_and_clean_air(self) -> None:
        proc = BME680IAQProcessor(warmup_samples=5)
        for _ in range(4):
            res = proc.update(make_reading(22.5, 40.0, 1013.0, 200_000.0))
            self.assertFalse(res.is_calibrated)
            self.assertEqual(res.label, "calibrating")

        res = proc.update(make_reading(22.5, 40.0, 1013.0, 200_000.0))
        self.assertTrue(res.is_calibrated)
        self.assertFalse(res.smoke_alert)
        self.assertGreaterEqual(res.iaq_score, 95.0)
        self.assertEqual(res.label, "excellent")

    def test_dirty_air_drops_score(self) -> None:
        proc = BME680IAQProcessor(warmup_samples=5)
        for _ in range(5):
            proc.update(make_reading(23.0, 42.0, 1013.0, 200_000.0))

        # Gradual drop to stale air (not an instantaneous spike, just degraded air)
        res = proc.update(make_reading(23.0, 42.0, 1013.0, 90_000.0))
        self.assertLess(res.iaq_score, 65.0)
        self.assertIn(res.label, ("moderate", "poor", "hazardous"))

    def test_smoke_spike_and_recovery(self) -> None:
        proc = BME680IAQProcessor(warmup_samples=5)
        for _ in range(6):
            proc.update(make_reading(23.0, 42.0, 1013.0, 200_000.0))

        # Sudden >38% drop in gas resistance simulates cigarette smoke / VOC burst
        smoke_res = proc.update(make_reading(23.2, 43.0, 1013.0, 55_000.0))
        self.assertTrue(smoke_res.smoke_alert)
        self.assertEqual(smoke_res.label, "hazardous")

        # Flush rolling window with clean air -> smoke alert clears
        recovered = None
        for _ in range(16):
            recovered = proc.update(make_reading(23.0, 42.0, 1013.0, 200_000.0))
        assert recovered is not None
        self.assertFalse(recovered.smoke_alert)
        self.assertEqual(recovered.label, "excellent")


if __name__ == "__main__":
    unittest.main()
