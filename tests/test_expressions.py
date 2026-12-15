"""Unit tests for Dona's Reachy Mini expression system."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import random
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.brain.alarms import AlarmItem, AlarmManager
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.robot.controller import RobotInterface
from dona.robot.expression_manager import (
    DEFAULT_EXPRESSIONS_YAML,
    ExpressionManager,
    IdleBreathingMove,
    TimeScaledMove,
)
from dona.sensors.iaq import IAQAssessment, make_reading


class _FakeRecordedMove:
    """Minimal stand-in matching reachy_mini RecordedMove timestamps & bounds check."""

    def __init__(self, name: str, duration: float = 0.2, sound_path: Path | None = None) -> None:
        self.description = name
        self._sound_path = sound_path
        self.timestamps = [0.0, duration * 0.5, duration]
        self._duration = duration
        self.evaluated_t: list[float] = []

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def sound_path(self) -> Path | None:
        return self._sound_path

    def evaluate(self, t: float):
        if t >= self.timestamps[-1]:
            raise RuntimeError("Tried to evaluate recorded move beyond its duration.")
        self.evaluated_t.append(t)
        head = np.eye(4, dtype=np.float64)
        head[0, 3] = float(t)
        antennas = np.array([t, -t], dtype=np.float64)
        body_yaw = float(t) * 0.1
        return head, antennas, body_yaw


class _FakeLibrary:
    def __init__(self, move_names: list[str], duration: float = 0.2) -> None:
        self._moves = {name: _FakeRecordedMove(name, duration=duration) for name in move_names}

    def list_moves(self) -> list[str]:
        return list(self._moves.keys())

    def get(self, name: str) -> _FakeRecordedMove:
        if name not in self._moves:
            raise KeyError(name)
        return self._moves[name]


class _FakeRobot(RobotInterface):
    def __init__(self, step_sleep: float = 0.05) -> None:
        self.step_sleep = step_sleep
        self.played_moves: list[tuple[str, float]] = []
        self.gestures: list[str] = []
        self.cancelled_flags: list[bool] = []
        self._cancel_event = threading.Event()
        self.started_event = threading.Event()

    def connect(self) -> None:
        return None

    def close(self) -> None:
        return None

    def read_mic_16k(self):
        return None

    def play_audio(self, samples, sample_rate: int) -> None:
        return None

    def play_wav(self, wav_path: Path) -> None:
        return None

    def gesture(self, name: str, doa_rad=None) -> None:
        self.gestures.append(name)

    def play_move(
        self,
        move,
        initial_goto_duration: float = 1.0,  # noqa: ARG002
        play_frequency: float = 100.0,  # noqa: ARG002
        sound: bool = False,  # noqa: ARG002
    ) -> bool:
        self._cancel_event.clear()
        desc = getattr(move, "description", type(move).__name__)
        dur = float(getattr(move, "duration", 0.0))
        self.played_moves.append((desc, dur))
        self.started_event.set()
        deadline = time.monotonic() + self.step_sleep
        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                return True
            time.sleep(0.005)
        return True

    def cancel_move(self, stop_audio: bool = False) -> None:
        self.cancelled_flags.append(stop_audio)
        self._cancel_event.set()


ALL_PRIMARY_MOVES = [
    "no1",
    "displeased1",
    "displeased2",
    "welcoming1",
    "loving1",
    "thoughtful1",
    "thoughtful2",
    "no_excited1",
    "shy1",
    "shy2",
    "curious1",
    "attentive1",
    "attentive2",
    "surprised1",
    "surprised2",
    "fear1",
    "furious1",
    "oops1",
    "oops2",
    "calming1",
    "laughing1",
    "laughing2",
    "inquiring2",
    "come1",
    "uncertain1",
    "frustrated1",
    "success1",
    "proud1",
    "sad1",
    "lonely1",
    "confused1",
    "incomprehensible2",
    "lost1",
    "cheerful1",
    "impatient1",
    "impatient2",
    "irritated1",
    "rage1",
]


class TestExpressionsConfigAndManager(unittest.TestCase):
    def test_yaml_contains_all_15_categories(self) -> None:
        mgr = ExpressionManager(config_path=DEFAULT_EXPRESSIONS_YAML, dry_run=True)
        try:
            expected = {
                "disagreeing",
                "sees_you",
                "thinking",
                "disapproving",
                "embarrassed",
                "suspicious",
                "listening",
                "sudden_change",
                "calming_down",
                "funny_idiom",
                "being_late",
                "obeyed",
                "sad_ignored",
                "stt_tts_failure",
                "morning_alarm",
            }
            self.assertEqual(set(mgr.list_categories()), expected)
        finally:
            mgr.close()

    def test_no_consecutive_repeats_for_multi_move_categories(self) -> None:
        lib = _FakeLibrary(ALL_PRIMARY_MOVES)
        mgr = ExpressionManager(
            robot=_FakeRobot(step_sleep=0.0),
            move_loader=lambda _id: lib,
            rng=random.Random(42),
        )
        try:
            for category in (
                "disagreeing",
                "sees_you",
                "thinking",
                "embarrassed",
                "listening",
                "funny_idiom",
                "obeyed",
                "sad_ignored",
                "stt_tts_failure",
            ):
                last_move = None
                for _ in range(30):
                    res = mgr.play(category, blocking=True)
                    self.assertTrue(res.accepted)
                    self.assertEqual(len(res.moves), 1)
                    self.assertNotEqual(
                        res.moves[0],
                        last_move,
                        f"Category {category} repeated {last_move} consecutively",
                    )
                    last_move = res.moves[0]
        finally:
            mgr.close()

    def test_optional_shy2_skipped_when_missing(self) -> None:
        moves_without_shy2 = [m for m in ALL_PRIMARY_MOVES if m != "shy2"]
        lib = _FakeLibrary(moves_without_shy2)
        mgr = ExpressionManager(
            robot=_FakeRobot(step_sleep=0.0),
            move_loader=lambda _id: lib,
            rng=random.Random(7),
        )
        try:
            for _ in range(10):
                res = mgr.play("embarrassed", blocking=True)
                self.assertEqual(res.moves, ["shy1"])
        finally:
            mgr.close()

    def test_escalation_morning_alarm_and_being_late_and_reset(self) -> None:
        lib = _FakeLibrary(ALL_PRIMARY_MOVES)
        mgr = ExpressionManager(
            robot=_FakeRobot(step_sleep=0.0),
            move_loader=lambda _id: lib,
            rng=random.Random(99),
        )
        try:
            r0 = mgr.play("morning_alarm", advance=True, blocking=True)
            r1 = mgr.play("morning_alarm", advance=True, blocking=True)
            r2 = mgr.play("morning_alarm", advance=True, blocking=True)
            r3 = mgr.play("morning_alarm", advance=True, blocking=True)
            r4 = mgr.play("morning_alarm", advance=True, blocking=True)
            r5 = mgr.play("morning_alarm", advance=True, blocking=True)
            self.assertEqual(r0.moves, ["cheerful1"])
            self.assertIn(r1.moves[0], ("impatient1", "impatient2"))
            self.assertEqual(r2.moves, ["irritated1"])
            self.assertEqual(r3.moves, ["frustrated1"])
            self.assertEqual(r4.moves, ["rage1"])
            self.assertEqual(r5.moves, ["rage1"])  # clamped at final stage

            mgr.reset_escalation("morning_alarm")
            self.assertEqual(mgr.get_escalation_step("morning_alarm"), 0)
            after_reset = mgr.play("morning_alarm", blocking=True)
            self.assertEqual(after_reset.moves, ["cheerful1"])

            late_steps = [
                mgr.being_late_step_for_minutes(15.0),
                mgr.being_late_step_for_minutes(5.0),
                mgr.being_late_step_for_minutes(0.0),
                mgr.being_late_step_for_minutes(-5.0),
            ]
            self.assertEqual(late_steps, [0, 1, 2, 3])
            late_moves = [mgr.play("being_late", step=s, blocking=True).moves[0] for s in late_steps]
            self.assertEqual(late_moves, ["inquiring2", "come1", "uncertain1", "frustrated1"])
            mgr.reset_escalation("being_late")
            self.assertEqual(mgr.get_escalation_step("being_late"), 0)
        finally:
            mgr.close()

    def test_sudden_change_event_types_and_oops_chaining(self) -> None:
        lib = _FakeLibrary(ALL_PRIMARY_MOVES)
        mgr = ExpressionManager(
            robot=_FakeRobot(step_sleep=0.0),
            move_loader=lambda _id: lib,
        )
        try:
            surprised = mgr.play("sudden_change", event_type="surprised", blocking=True)
            fear = mgr.play("sudden_change", event_type="fear", blocking=True)
            furious = mgr.play("sudden_change", event_type="furious", blocking=True)
            oops_shy = mgr.play(
                "sudden_change",
                event_type="oops",
                extra_categories=["embarrassed"],
                blocking=True,
            )

            self.assertIn(surprised.moves[0], ("surprised1", "surprised2"))
            self.assertEqual(fear.moves, ["fear1"])
            self.assertEqual(fear.priority, 100)
            self.assertEqual(furious.moves, ["furious1"])
            self.assertEqual(furious.priority, 100)
            self.assertEqual(len(oops_shy.moves), 2)
            self.assertIn(oops_shy.moves[0], ("oops1", "oops2"))
            self.assertIn(oops_shy.moves[1], ("shy1", "shy2"))
        finally:
            mgr.close()

    def test_time_scaled_move_slow_playback_and_hold_clamping(self) -> None:
        base = _FakeRecordedMove("curious1", duration=2.0)
        slow = TimeScaledMove(base, speed=0.7, hold_sec=1.5)
        self.assertAlmostEqual(slow.duration, (2.0 / 0.7) + 1.5, places=4)

        # Evaluate throughout both active playback and the trailing 1.5s hold period.
        for t in (0.0, 1.0, 2.0, 2.0 / 0.7, slow.duration - 1e-4, slow.duration + 0.5):
            head, _, _ = slow.evaluate(t)
            self.assertLess(head[0, 3], base.timestamps[-1])

        # Verify hold keeps final pose constant near timestamps[-1].
        head_hold_start, _, _ = slow.evaluate(slow.duration - 1.0)
        head_hold_end, _, _ = slow.evaluate(slow.duration)
        self.assertAlmostEqual(head_hold_start[0, 3], head_hold_end[0, 3], places=6)

    def test_suspicious_plays_slow_curious_plus_optional_side_eye(self) -> None:
        primary = _FakeLibrary(ALL_PRIMARY_MOVES, duration=2.0)
        community = _FakeLibrary(["side-eye"], duration=1.0)
        robot = _FakeRobot(step_sleep=0.0)
        mgr = ExpressionManager(
            robot=robot,
            side_eye_dataset="community/side-eye",
            move_loader=lambda ds: community if "side-eye" in ds else primary,
        )
        try:
            res = mgr.play("suspicious", blocking=True)
            self.assertTrue(res.accepted)
            self.assertEqual(res.moves, ["curious1", "side-eye"])
            self.assertEqual(len(robot.played_moves), 2)
            self.assertAlmostEqual(robot.played_moves[0][1], (2.0 / 0.7) + 1.5, places=3)
            self.assertAlmostEqual(robot.played_moves[1][1], 1.0, places=3)
        finally:
            mgr.close()

    def test_priority_preemption_and_non_interruption(self) -> None:
        lib = _FakeLibrary(ALL_PRIMARY_MOVES)
        robot = _FakeRobot(step_sleep=0.2)
        mgr = ExpressionManager(robot=robot, move_loader=lambda _id: lib)
        try:
            # Start normal-priority move (priority=50)
            first = mgr.play("sees_you")
            self.assertTrue(first.accepted)
            self.assertTrue(robot.started_event.wait(timeout=1.0))

            # Equal or lower priority must NOT interrupt active move
            rejected_lower = mgr.play("listening")
            self.assertFalse(rejected_lower.accepted)
            self.assertEqual(rejected_lower.reason, "lower_or_equal_priority_busy")

            rejected_equal = mgr.play("disagreeing")
            self.assertFalse(rejected_equal.accepted)

            # Higher priority (alarm=80 > normal=50) MUST preempt without stopping audio
            alarm_res = mgr.play("morning_alarm", step=0)
            self.assertTrue(alarm_res.accepted)
            self.assertTrue(alarm_res.preempted)
            self.assertIn(False, robot.cancelled_flags)

            # Smoke (100 > alarm=80) MUST preempt alarm
            smoke_res = mgr.play("sudden_change", event_type="fear", blocking=True)
            self.assertTrue(smoke_res.accepted)
            self.assertTrue(smoke_res.preempted)
            self.assertTrue(mgr.wait_idle(timeout=1.0))
        finally:
            mgr.close()

    def test_idle_breathing_move_smooth_bounded_and_phase_continuous(self) -> None:
        m1 = IdleBreathingMove(duration_sec=4.0, phase_offset_sec=0.0)
        m2 = IdleBreathingMove(duration_sec=4.0, phase_offset_sec=4.0)
        self.assertIsNone(m1.sound_path)
        self.assertAlmostEqual(m1.duration, 4.0)

        for t in (0.0, 1.0, 2.5, 4.0):
            head, antennas, body_yaw = m1.evaluate(t)
            self.assertEqual(head.shape, (4, 4))
            self.assertEqual(antennas.shape, (2,))
            self.assertEqual(body_yaw, 0.0)
            self.assertLessEqual(abs(head[2, 3]), 0.005)  # z within +-5 mm

        # Continuity across cycle boundary (m1 at t=4.0 == m2 at t=0.0)
        head_end, ant_end, _ = m1.evaluate(4.0)
        head_next, ant_next, _ = m2.evaluate(0.0)
        self.assertTrue(np.allclose(head_end, head_next, atol=1e-6))
        self.assertTrue(np.allclose(ant_end, ant_next, atol=1e-6))

    def test_auto_idle_starts_preempted_by_listening_and_resumes(self) -> None:
        lib = _FakeLibrary(ALL_PRIMARY_MOVES)
        robot = _FakeRobot(step_sleep=0.15)
        mgr = ExpressionManager(robot=robot, move_loader=lambda _id: lib, auto_idle=False)
        try:
            mgr.idle_config["resume_delay_sec"] = 0.02
            mgr.idle_config["cycle_duration_sec"] = 1.0
            mgr.start_idle()

            self.assertTrue(robot.started_event.wait(timeout=1.0))
            status = mgr.get_status()
            self.assertTrue(status["idle_enabled"])
            self.assertTrue(status["is_idle_moving"])

            # Any real expression (listening=15 > idle=0) must preempt idle without stopping audio.
            res = mgr.play("listening", blocking=True)
            self.assertTrue(res.accepted)
            self.assertTrue(res.preempted)
            self.assertIn(False, robot.cancelled_flags)
            self.assertTrue(mgr.wait_idle(timeout=1.0))

            # Idle should resume cleanly and stop when requested.
            time.sleep(0.05)
            self.assertTrue(any(desc == "idle_breathing" for desc, _ in robot.played_moves))
            mgr.stop_idle()
            self.assertFalse(mgr.get_status()["idle_enabled"])
        finally:
            mgr.close()


class TestStateAlarmsIntegration(unittest.TestCase):
    def test_alarm_snooze_count_persistence_and_reset(self) -> None:
        mgr = AlarmManager()
        now = datetime(2026, 12, 15, 8, 0, 0)
        item = mgr.add_alarm_at(8, 1, label="Morning", now=now)
        polled = mgr.poll_due(now_wall=now + timedelta(minutes=2), now_mono=100.0)
        self.assertIsNotNone(polled)
        self.assertEqual(mgr.get_ringing_snooze_count(), 0)

        mgr.snooze_alarm(item.id, minutes=5, now=now + timedelta(minutes=2))
        mgr.poll_due(now_wall=now + timedelta(minutes=8), now_mono=200.0)
        self.assertEqual(mgr.get_ringing_snooze_count(), 1)

        mgr.snooze_alarm(item.id, minutes=5, now=now + timedelta(minutes=8))
        mgr.poll_due(now_wall=now + timedelta(minutes=14), now_mono=300.0)
        self.assertEqual(mgr.get_ringing_snooze_count(), 2)

        roundtrip = AlarmItem.from_dict(mgr.list_active()[0])
        self.assertEqual(roundtrip.snooze_count, 2)

        stopped = mgr.dismiss_alarm(item.id)
        self.assertEqual(stopped[0].snooze_count, 0)

    def test_state_patience_sees_you_and_intents(self) -> None:
        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)
        present_r = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        away_r = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=False)

        # Initialize baseline present, leave for 12s (< 60s empty callout), then walk back in -> sees_you
        self.assertIsNone(state.evaluate(present_r, iaq, now_mono=100.0))
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=110.0))
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=122.0))
        ev = state.evaluate(present_r, iaq, now_mono=125.0)
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev.kind, "sees_you")
        self.assertEqual(ev.expression_category, "sees_you")

        # Sudden temp drop detection for immediate surprised expression
        self.assertIsNone(state.detect_sudden_sensor_change(make_reading(23.0, 45.0, 1013.0, 190_000.0), now_mono=200.0))
        self.assertEqual(
            state.detect_sudden_sensor_change(make_reading(19.0, 45.0, 1013.0, 190_000.0), now_mono=202.0),
            "surprised",
        )

        # Intent classifiers & patience adjustments
        state.escalation_levels["smoke"] = 1
        state.adjust_patience(-40)
        self.assertEqual(state.classify_user_intent("It's just perfume, mom!"), "false_alarm")
        self.assertGreater(state.patience, 60)
        self.assertEqual(state.classify_user_intent("Calm down mom"), "calming_down")
        self.assertEqual(state.classify_user_intent("I'm going to skip lunch"), "disagreeing")
        self.assertEqual(
            state.classify_reply_expression("It's raining cats and dogs, honey!"),
            "funny_idiom",
        )

    def test_admin_expression_endpoints_and_ui_section(self) -> None:
        from starlette.testclient import TestClient

        from dona.main import build_runtime
        from dona.web.server import create_admin_app

        cfg = DonaConfig()
        runtime = build_runtime(cfg, mock_sensors=True, ui_only=True)
        app = create_admin_app(runtime, runtime.hub)
        try:
            with TestClient(app) as client:
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                html = home.text
                self.assertIn('id="tab-expressions"', html)
                self.assertIn("triggerExpression", html)
                for cat in ("morning_alarm", "being_late", "suspicious", "idle"):
                    self.assertIn(cat, html)

                st = client.get("/api/state").json()
                self.assertIn("patience", st["brain"])
                self.assertIn("idle_enabled", st["expression"])

                r1 = client.post("/api/expression", json={"category": "sees_you", "force": True})
                self.assertEqual(r1.status_code, 200)
                self.assertTrue(r1.json()["ok"])

                r2 = client.post(
                    "/api/expression",
                    json={
                        "category": "sudden_change",
                        "event_type": "oops",
                        "extra_categories": ["embarrassed"],
                        "force": True,
                    },
                )
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(len(r2.json()["moves"]), 2)

                r3 = client.post(
                    "/api/expression",
                    json={"category": "morning_alarm", "step": 4, "force": True},
                )
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(r3.json()["moves"], ["rage1"])

                self.assertEqual(
                    client.post("/api/expression/idle", json={"enabled": True}).status_code,
                    200,
                )
                self.assertTrue(client.post("/api/expression/idle", json={"enabled": False}).json()["ok"])
                self.assertTrue(
                    client.post("/api/expression/reset", json={"category": "morning_alarm"}).json()["ok"]
                )
                self.assertTrue(client.post("/api/expression/stop").json()["ok"])
        finally:
            runtime.expressions.close()


if __name__ == "__main__":
    unittest.main()
