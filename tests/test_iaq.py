"""Unit tests for BME680IAQProcessor calibration, IAQ scoring, and smoke detection."""

from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.sensors.iaq import BME680IAQProcessor, compensate_bme680_temp_humidity, make_reading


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

    def test_bme680_temp_humidity_compensation_and_warmup_ramp(self) -> None:
        # Steady-state (uptime unknown or 3600s): 27.0 C / 35.46% RH with -4.0 C -> ~23.0 C / ~45.0% RH
        t_none, h_none, applied_none = compensate_bme680_temp_humidity(27.0, 35.46, -4.0, uptime_sec=None)
        self.assertEqual(t_none, 23.0)
        self.assertAlmostEqual(h_none, 45.0, delta=0.2)
        self.assertEqual(applied_none, -4.0)

        t_warm, h_warm, applied_warm = compensate_bme680_temp_humidity(27.0, 35.46, -4.0, uptime_sec=3600.0)
        self.assertEqual(t_warm, 23.0)
        self.assertAlmostEqual(h_warm, 45.0, delta=0.2)
        self.assertEqual(applied_warm, -4.0)

        # Cold start (uptime=0): 0.0 offset applied -> raw identity
        t_cold, h_cold, applied_cold = compensate_bme680_temp_humidity(27.0, 35.46, -4.0, uptime_sec=0.0)
        self.assertEqual(t_cold, 27.0)
        self.assertEqual(h_cold, 35.46)
        self.assertEqual(applied_cold, 0.0)

        # 1 time constant (180s): offset = -4.0 * (1 - exp(-1)) ~= -2.53
        _, _, applied_tau = compensate_bme680_temp_humidity(
            27.0, 35.46, -4.0, uptime_sec=180.0, warmup_tau_sec=180.0
        )
        self.assertAlmostEqual(applied_tau, -4.0 * (1.0 - math.exp(-1.0)), delta=0.05)

        # Zero offset returns exact identity
        t_zero, h_zero, applied_zero = compensate_bme680_temp_humidity(24.2, 48.5, 0.0, uptime_sec=500.0)
        self.assertEqual(t_zero, 24.2)
        self.assertEqual(h_zero, 48.5)
        self.assertEqual(applied_zero, 0.0)


if __name__ == "__main__":
    unittest.main()
