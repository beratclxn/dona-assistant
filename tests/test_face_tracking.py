"""Unit tests for Dona's Reachy Mini face tracking, gaze blending, state triggers, and Admin API."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.brain.persona import build_system_prompt
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.robot.expression_manager import IdleBreathingMove
from dona.robot.face_tracker import FaceDetection, FaceTracker, _OpenCVFaceDetector
from dona.sensors.iaq import IAQAssessment, make_reading


class TestFaceTracker(unittest.TestCase):
    def test_coordinate_mapping_deadzone_ema_and_hold_decay(self) -> None:
        det_holder: list[FaceDetection | None] = [FaceDetection(0.5, 0.4, 0.2, 0.2)]
        tracker = FaceTracker(
            enabled=True,
            max_yaw_deg=30.0,
            max_pitch_deg=15.0,
            ema_alpha=0.5,
            deadzone_norm=0.06,
            hold_sec=2.0,
            decay_sec=2.0,
            reappear_sec=10.0,
            detector=lambda _frame: det_holder[0],
        )
        dummy_frame = np.zeros((120, 160, 3), dtype=np.uint8)

        # First frame with no face sets baseline so later appearance triggers sees_you.
        det_holder[0] = None
        tracker.process_frame(dummy_frame, now_mono=100.0)
        self.assertFalse(tracker.consume_face_appeared())
        self.assertEqual(tracker.get_gaze_target(now_mono=100.0), (0.0, 0.0, 0.0))

        # Face appears on right/bottom side of image -> yaw negative (right), pitch positive (down).
        det_holder[0] = FaceDetection(0.5, 0.4, 0.2, 0.2)
        tracker.process_frame(dummy_frame, now_mono=101.0)
        self.assertTrue(tracker.consume_face_appeared())
        self.assertFalse(tracker.consume_face_appeared())
        yaw, pitch, weight = tracker.get_gaze_target(now_mono=101.0)
        self.assertLess(yaw, 0.0)
        self.assertGreater(pitch, 0.0)
        self.assertEqual(weight, 1.0)
        self.assertEqual(tracker.seconds_since_face_seen(now_mono=101.0), 0.0)

        # Hold period (within 2.0s after face vanishes) keeps weight == 1.0
        det_holder[0] = None
        tracker.process_frame(dummy_frame, now_mono=102.5)
        _, _, hold_w = tracker.get_gaze_target(now_mono=102.5)
        self.assertEqual(hold_w, 1.0)

        # Mid-decay (lost for 3.0s -> 1.0s past 2.0s hold over 2.0s decay => 0.5 weight)
        _, _, mid_w = tracker.get_gaze_target(now_mono=104.0)
        self.assertAlmostEqual(mid_w, 0.5, places=3)

        # Fully decayed after hold + decay (4.0s lost -> 0.0 weight)
        y_end, p_end, end_w = tracker.get_gaze_target(now_mono=105.5)
        self.assertEqual((y_end, p_end, end_w), (0.0, 0.0, 0.0))

        # Deadzone keeps tiny center offsets at 0
        det_holder[0] = FaceDetection(0.02, -0.02, 0.2, 0.2)
        tracker.process_frame(dummy_frame, now_mono=120.0)
        yaw_dz, pitch_dz, w_dz = tracker.get_gaze_target(now_mono=120.0)
        self.assertEqual(w_dz, 1.0)
        self.assertAlmostEqual(yaw_dz, 0.0, places=5)
        self.assertAlmostEqual(pitch_dz, 0.0, places=5)

    def test_opencv_haar_detector_loads_and_handles_blank_frame(self) -> None:
        detector = _OpenCVFaceDetector()
        self.assertTrue(detector._ensure_loaded())
        blank = np.zeros((240, 320, 3), dtype=np.uint8)
        self.assertIsNone(detector(blank))

    def test_idle_breathing_blends_with_gaze_provider(self) -> None:
        gaze = [20.0, -10.0, 1.0]
        move = IdleBreathingMove(
            duration_sec=10.0,
            yaw_amp_deg=8.0,
            pitch_amp_deg=0.0,
            roll_amp_deg=0.0,
            gaze_provider=lambda: (gaze[0], gaze[1], gaze[2]),
        )
        head_locked, _, _ = move.evaluate(1.5)
        # Rotation forward x axis should point +y left for +20 deg yaw.
        self.assertGreater(head_locked[1, 0], 0.25)

        # Dropping weight to 0 returns to symmetric wander without errors.
        gaze[2] = 0.0
        head_wander, antennas, body_yaw = move.evaluate(1.5)
        self.assertEqual(head_wander.shape, (4, 4))
        self.assertEqual(antennas.shape, (2,))
        self.assertEqual(body_yaw, 0.0)

    def test_eye_in_head_holds_angle_when_centered_and_slew_smooths(self) -> None:
        det_holder: list[FaceDetection | None] = [FaceDetection(0.6, 0.4, 0.2, 0.2)]
        tracker = FaceTracker(
            enabled=True,
            max_yaw_deg=28.0,
            max_pitch_deg=15.0,
            ema_alpha=0.5,
            deadzone_norm=0.12,
            yaw_gain_deg=10.0,
            pitch_gain_deg=6.0,
            max_step_yaw_deg=6.0,
            max_step_pitch_deg=4.0,
            detector=lambda _frame: det_holder[0],
        )
        dummy_frame = np.zeros((120, 160, 3), dtype=np.uint8)

        # Turn right/down toward an off-center face across two frames
        tracker.process_frame(dummy_frame, now_mono=10.0)
        tracker.process_frame(dummy_frame, now_mono=10.2)
        turned_yaw, turned_pitch, turned_w = tracker.get_gaze_target(now_mono=10.2)
        self.assertLess(turned_yaw, -5.0)
        self.assertGreater(turned_pitch, 2.0)
        self.assertEqual(turned_w, 1.0)

        # Once the head turns, the face centers inside the deadzone: angle MUST hold steady (no snap-back to 0!)
        det_holder[0] = FaceDetection(0.04, -0.03, 0.2, 0.2)
        tracker.process_frame(dummy_frame, now_mono=10.4)
        held_yaw, held_pitch, _ = tracker.get_gaze_target(now_mono=10.4)
        self.assertAlmostEqual(held_yaw, turned_yaw, places=5)
        self.assertAlmostEqual(held_pitch, turned_pitch, places=5)

        # IdleBreathingMove 50Hz slew-rate limiter caps sudden target jumps per 20ms frame
        gaze = [0.0, 0.0, 1.0]
        move = IdleBreathingMove(
            duration_sec=10.0,
            yaw_amp_deg=8.0,
            pitch_amp_deg=0.0,
            roll_amp_deg=0.0,
            max_yaw_rate_deg_s=25.0,
            gaze_provider=lambda: (gaze[0], gaze[1], gaze[2]),
        )
        move.evaluate(0.0)
        gaze[0] = 25.0  # Instant 25 deg step request
        move.evaluate(0.02)  # 20ms later -> max 25 * 0.02 = 0.5 deg change allowed
        self.assertLessEqual(abs(move._smooth_yaw_deg), 0.51)

        # When locked (weight == 1.0), horizontal wander wobble is completely disabled
        gaze[0] = 0.0
        move._smooth_yaw_deg = 0.0
        head1, _, _ = move.evaluate(0.04)
        head2, _, _ = move.evaluate(0.50)
        self.assertTrue(np.allclose(head1[:3, :3], head2[:3, :3], atol=1e-6))


class TestFaceStateAndAdminAPI(unittest.TestCase):
    def test_state_triggers_sees_you_and_ignored_no_eye_contact(self) -> None:
        cfg = DonaConfig()
        cfg.face_ignored_sec = 120.0
        cfg.global_alert_cooldown_sec = 30.0
        state = DonaStateMachine(config=cfg)
        reading = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        # Face just appeared triggers sees_you immediately
        ev1 = state.evaluate(reading, iaq, now_mono=100.0, face_just_appeared=True, seconds_since_face=0.0)
        self.assertIsNotNone(ev1)
        assert ev1 is not None
        self.assertEqual(ev1.kind, "sees_you")
        self.assertEqual(ev1.expression_category, "sees_you")

        # Present on radar, no face seen for >= 120s -> stage 1 silent sulk (no speech)
        ev2 = state.evaluate(reading, iaq, now_mono=200.0, face_just_appeared=False, seconds_since_face=135.0)
        self.assertIsNotNone(ev2)
        assert ev2 is not None
        self.assertEqual(ev2.kind, "ignored_no_eye_contact")
        self.assertEqual(ev2.expression_category, "sad_ignored")
        self.assertEqual(ev2.escalation_level, 1)
        self.assertTrue(ev2.silent_only)
        self.assertLess(state.patience, 100)

        # Still ignored after cooldown -> stage 2 escalates to spoken guilt-trip
        ev3 = state.evaluate(reading, iaq, now_mono=900.0, face_just_appeared=False, seconds_since_face=835.0)
        self.assertIsNotNone(ev3)
        assert ev3 is not None
        self.assertEqual(ev3.kind, "ignored_no_eye_contact")
        self.assertEqual(ev3.escalation_level, 2)
        self.assertFalse(ev3.silent_only)

        # Eye contact resets ignored_no_eye_contact escalation cleanly
        state.evaluate(reading, iaq, now_mono=910.0, face_just_appeared=False, seconds_since_face=0.0)
        self.assertNotIn("ignored_no_eye_contact", state.escalation_levels)

        # Prompt grounding accurately reflects Reachy Mini camera eye-contact capability
        prompt = build_system_prompt(state, reading, iaq, None)
        self.assertNotIn("NO camera", prompt)
        self.assertIn("camera ONLY detects whether a single face", prompt)

    def test_sees_you_cooldown_2h_and_no_glance_spam(self) -> None:
        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg)
        self.assertEqual(state.cooldowns["sees_you"], 7200.0)
        present_r = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        away_r = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=False)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)

        # Initial sighting triggers sees_you once
        ev1 = state.evaluate(present_r, iaq, now_mono=100.0, face_just_appeared=True, seconds_since_face=0.0)
        self.assertIsNotNone(ev1)
        assert ev1 is not None
        self.assertEqual(ev1.kind, "sees_you")
        self.assertNotIn("There's my sweetheart!", ev1.prompt_hint)

        # Leaving and returning within 2 hours (< 7200s since t=100) must be blocked by 2h cooldown
        self.assertIsNone(state.evaluate(present_r, iaq, now_mono=3495.0))
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=3500.0))
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=3515.0))
        self.assertIsNone(state.evaluate(present_r, iaq, now_mono=3520.0))

        # Even glancing away and back later while remaining in room must NOT trigger camera sees_you
        self.assertIsNone(state.evaluate(present_r, iaq, now_mono=8000.0, face_just_appeared=True, seconds_since_face=0.0))

        # Leaving and returning after >= 7200s triggers sees_you again
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=8010.0))
        self.assertIsNone(state.evaluate(away_r, iaq, now_mono=8025.0))
        ev2 = state.evaluate(present_r, iaq, now_mono=8030.0)
        self.assertIsNotNone(ev2)
        assert ev2 is not None
        self.assertEqual(ev2.kind, "sees_you")

    def test_admin_face_tracking_endpoint_snapshot_and_ui(self) -> None:
        from starlette.testclient import TestClient

        from dona.main import build_runtime
        from dona.web.server import create_admin_app

        cfg = DonaConfig()
        runtime = build_runtime(cfg, mock_sensors=True, ui_only=True)
        app = create_admin_app(runtime, runtime.hub)
        try:
            with TestClient(app) as client:
                html = client.get("/").text
                self.assertIn("btn-face-track-toggle", html)
                self.assertIn("toggleFaceTracking", html)

                st = client.get("/api/state").json()
                self.assertIn("face_tracking", st)
                self.assertTrue(st["face_tracking"]["enabled"])

                off_res = client.post("/api/face_tracking", json={"enabled": False})
                self.assertEqual(off_res.status_code, 200)
                self.assertFalse(off_res.json()["face_tracking"]["enabled"])

                on_res = client.post("/api/face_tracking", json={"enabled": True})
                self.assertEqual(on_res.status_code, 200)
                self.assertTrue(on_res.json()["face_tracking"]["enabled"])
        finally:
            runtime.face_tracker.stop()
            runtime.expressions.close()


if __name__ == "__main__":
    unittest.main()
