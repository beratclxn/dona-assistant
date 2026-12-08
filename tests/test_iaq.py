"""Unit tests for BME680IAQProcessor calibration, IAQ scoring, and smoke detection."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.sensors.iaq import BME680IAQProcessor, make_reading


class TestBME680IAQProcessor(unittest.TestCase):
    def test_calibration_and_clean_air(self) -> None:
        proc = BME680IAQProcessor(warmup_samples=5)
        for i in range(4):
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

    def test_ens160_clean_poor_and_smoke_spike(self) -> None:
        proc = BME680IAQProcessor()
        clean = proc.update(
            make_reading(23.0, 44.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=1, tvoc_ppb=30, eco2_ppm=450, ens_validity=0)
        )
        self.assertTrue(clean.is_calibrated)
        self.assertFalse(clean.smoke_alert)
        self.assertGreaterEqual(clean.iaq_score, 85.0)
        self.assertEqual(clean.label, "excellent")
        self.assertEqual(clean.validity_label, "normal")

        # Seed window, then test poor air
        for _ in range(4):
            proc.update(
                make_reading(23.0, 44.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=1, tvoc_ppb=35, eco2_ppm=460, ens_validity=0)
            )
        poor = proc.update(
            make_reading(24.0, 48.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=4, tvoc_ppb=680, eco2_ppm=1600, ens_validity=0)
        )
        self.assertLess(poor.iaq_score, 45.0)
        self.assertIn(poor.label, ("poor", "hazardous"))

        smoke = proc.update(
            make_reading(24.5, 48.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=5, tvoc_ppb=1500, eco2_ppm=2400, ens_validity=0)
        )
        self.assertTrue(smoke.smoke_alert)
        self.assertEqual(smoke.label, "hazardous")

    def test_ens160_warmup_and_invalid_handling(self) -> None:
        proc = BME680IAQProcessor()
        inv = proc.update(
            make_reading(22.5, 45.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=0, tvoc_ppb=0, eco2_ppm=400, ens_validity=3)
        )
        self.assertFalse(inv.is_calibrated)
        self.assertEqual(inv.label, "calibrating")
        self.assertEqual(inv.validity_label, "invalid")

        warm = proc.update(
            make_reading(22.5, 45.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=0, tvoc_ppb=0, eco2_ppm=400, ens_validity=1)
        )
        self.assertFalse(warm.is_calibrated)
        self.assertEqual(warm.label, "calibrating")
        self.assertEqual(warm.validity_label, "warm-up")

        # Extreme VOC spike during warm-up should still trigger smoke alert immediately
        spike = proc.update(
            make_reading(22.5, 45.0, 0.0, 0.0, sensor_type="ens160_aht21", aqi=5, tvoc_ppb=1300, eco2_ppm=1800, ens_validity=1)
        )
        self.assertTrue(spike.smoke_alert)
        self.assertTrue(spike.is_calibrated)


if __name__ == "__main__":
    unittest.main()
