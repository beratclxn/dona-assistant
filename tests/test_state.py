"""Unit tests for DonaStateMachine priorities, mood escalation, and acknowledgements."""

from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.brain.persona import build_system_prompt
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.sensors.iaq import IAQAssessment, make_reading


class TestDonaStateMachine(unittest.TestCase):
    def _cfg(self) -> DonaConfig:
        cfg = DonaConfig()
        cfg.hydration_interval_min = 30.0
        cfg.empty_room_callout_sec = 20.0
        return cfg

    def test_smoke_overrides_other_alerts(self) -> None:
        state = DonaStateMachine(config=self._cfg(), last_hydrated_monotonic=0.0)
        reading = make_reading(30.0, 45.0, 1013.0, 40_000.0, present=True)
        iaq = IAQAssessment(
            iaq_score=20.0,
            label="hazardous",
            gas_baseline_ohm=200_000.0,
            smoke_alert=True,
            is_calibrated=True,
        )
        ev = state.evaluate(reading, iaq, now_mono=3600.0)
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev.kind, "smoke")
        self.assertIn(ev.target_mood, ("anxious", "scolding"))

    def test_hydration_disabled_by_default(self) -> None:
        cfg = self._cfg()
        self.assertFalse(cfg.hydration_enabled)
        state = DonaStateMachine(config=cfg, last_hydrated_monotonic=0.0)
        reading = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        self.assertIsNone(state.evaluate(reading, iaq, now_mono=7200.0))
        cleared = state.process_user_acknowledgement("I drank water", now_mono=7205.0)
        self.assertNotIn("hydration", cleared)

        prompt = build_system_prompt(state, reading, iaq, None).lower()
        self.assertNotIn("water", prompt)
        self.assertNotIn("hydrat", prompt)

    def test_hydration_escalation_and_reset(self) -> None:
        cfg = self._cfg()
        cfg.hydration_enabled = True
        cfg.global_alert_cooldown_sec = 30.0
        state = DonaStateMachine(config=cfg, last_hydrated_monotonic=100.0)
        state.cooldowns["hydration"] = 60.0
        reading = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        ev1 = state.evaluate(reading, iaq, now_mono=2000.0)
        self.assertIsNotNone(ev1)
        assert ev1 is not None
        self.assertEqual(ev1.kind, "hydration")
        self.assertEqual(ev1.escalation_level, 1)
        self.assertEqual(ev1.target_mood, "calm")

        ev2 = state.evaluate(reading, iaq, now_mono=2070.0)
        self.assertIsNotNone(ev2)
        assert ev2 is not None
        self.assertEqual(ev2.escalation_level, 2)
        self.assertEqual(ev2.target_mood, "worried")

        cleared = state.process_user_acknowledgement("Okay mom, I just drank a glass of water!", now_mono=2075.0)
        self.assertIn("hydration", cleared)
        self.assertEqual(state.current_mood, "calm")
        self.assertIsNone(state.evaluate(reading, iaq, now_mono=2080.0))

    def test_empty_room_callout_fires_once_until_return(self) -> None:
        state = DonaStateMachine(config=self._cfg(), last_present_monotonic=100.0, last_hydrated_monotonic=100.0)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)
        away = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=False)

        # Too early (< 20s)
        self.assertIsNone(state.evaluate(away, iaq, now_mono=110.0))

        # After 25s away -> empty room callout
        ev = state.evaluate(away, iaq, now_mono=125.0)
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev.kind, "empty_room")

        # Should not fire repeatedly while still empty
        self.assertIsNone(state.evaluate(away, iaq, now_mono=500.0))

        # User returns, then leaves again -> resets empty_room_called_out
        back = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        state.evaluate(back, iaq, now_mono=510.0)
        self.assertFalse(state.empty_room_called_out)

    def test_punctuality_scolding_when_overdue(self) -> None:
        now = datetime(2026, 12, 2, 12, 0, 0)
        state = DonaStateMachine(config=self._cfg(), last_hydrated_monotonic=100.0)
        state.add_schedule_item("Robotics Lab", now - timedelta(minutes=3))
        reading = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        ev = state.evaluate(reading, iaq, now_mono=200.0, now_wall=now)
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev.kind, "punctuality")
        self.assertEqual(ev.target_mood, "scolding")

    def test_ambient_alert_debounce_and_global_cooldown(self) -> None:
        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        # Warm room (28 C) is comfortably below the 40 C extreme threshold -> no alert
        warm = make_reading(28.0, 45.0, 1013.0, 190_000.0, present=True)
        self.assertIsNone(state.evaluate(warm, iaq, now_mono=100.0))
        self.assertIsNone(state.evaluate(warm, iaq, now_mono=200.0))

        # Momentary spike above 40 C (10s) then back to normal -> debounced, no alert
        hot = make_reading(42.0, 45.0, 1013.0, 190_000.0, present=True)
        normal = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        self.assertIsNone(state.evaluate(hot, iaq, now_mono=300.0))
        self.assertIsNone(state.evaluate(hot, iaq, now_mono=310.0))
        self.assertIsNone(state.evaluate(normal, iaq, now_mono=312.0))

        # Sustained > 40 C for >= 30s -> triggers temperature alert once
        self.assertIsNone(state.evaluate(hot, iaq, now_mono=400.0))
        self.assertIsNone(state.evaluate(hot, iaq, now_mono=420.0))
        ev_temp = state.evaluate(hot, iaq, now_mono=431.0)
        self.assertIsNotNone(ev_temp)
        assert ev_temp is not None
        self.assertEqual(ev_temp.kind, "temperature")

        # Sustained high humidity right after -> blocked during 120s global cooldown, fires after
        damp = make_reading(22.0, 85.0, 1013.0, 190_000.0, present=True)
        self.assertIsNone(state.evaluate(damp, iaq, now_mono=440.0))
        self.assertIsNone(state.evaluate(damp, iaq, now_mono=475.0))  # 44s < 120s global cooldown
        ev_hum = state.evaluate(damp, iaq, now_mono=560.0)  # 129s >= 120s global cooldown
        self.assertIsNotNone(ev_hum)
        assert ev_hum is not None
        self.assertEqual(ev_hum.kind, "humidity")


if __name__ == "__main__":
    unittest.main()
