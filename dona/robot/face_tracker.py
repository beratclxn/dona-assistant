"""Lightweight camera-based face tracking for Dona's Reachy Mini gaze and awareness."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import threading
import time
from typing import Any, Callable, Optional

import numpy as np

from dona.robot.controller import RobotInterface

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FaceDetection:
    """Normalized largest-face bounding center and size in [-1, 1] / [0, 1]."""

    cx_norm: float
    cy_norm: float
    w_norm: float
    h_norm: float


class _OpenCVFaceDetector:
    """OpenCV Haar-cascade frontal/profile face detector with lazy initialization."""

    def __init__(self, max_width: int = 320) -> None:
        self.max_width = max(120, int(max_width))
        self.available = False
        self._cv2 = None
        self._frontal = None
        self._profile = None
        self._initialized = False

    def _ensure_loaded(self) -> bool:
        if self._initialized:
            return self.available
        self._initialized = True
        try:
            import cv2  # type: ignore

            cascades_dir = cv2.data.haarcascades
            frontal = cv2.CascadeClassifier(cascades_dir + "haarcascade_frontalface_default.xml")
            if frontal.empty():
                logger.warning("OpenCV frontal face Haar cascade failed to load.")
                self.available = False
                return False
            profile = cv2.CascadeClassifier(cascades_dir + "haarcascade_profileface.xml")
            self._cv2 = cv2
            self._frontal = frontal
            self._profile = None if profile.empty() else profile
            self.available = True
            return True
        except Exception as exc:
            logger.info("OpenCV face detector unavailable (%s); continuing without vision tracking.", exc)
            self.available = False
            return False

    def __call__(self, frame: np.ndarray) -> Optional[FaceDetection]:
        if not self._ensure_loaded():
            return None
        if frame is None or frame.ndim < 2 or frame.shape[0] < 16 or frame.shape[1] < 16:
            return None

        cv2 = self._cv2
        assert cv2 is not None and self._frontal is not None

        h, w = frame.shape[:2]
        if w > self.max_width:
            scale = self.max_width / float(w)
            small_w = self.max_width
            small_h = max(16, int(round(h * scale)))
            resized = cv2.resize(frame, (small_w, small_h), interpolation=cv2.INTER_LINEAR)
        else:
            resized = frame
            small_w, small_h = w, h

        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY) if resized.ndim == 3 else resized
        gray = cv2.equalizeHist(gray)

        faces = self._frontal.detectMultiScale(
            gray,
            scaleFactor=1.15,
            minNeighbors=5,
            minSize=(36, 36),
        )
        if (faces is None or len(faces) == 0) and self._profile is not None:
            faces = self._profile.detectMultiScale(
                gray,
                scaleFactor=1.15,
                minNeighbors=5,
                minSize=(36, 36),
            )
        if faces is None or len(faces) == 0:
            return None

        # Track the largest face in frame.
        x, y, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
        cx_px = float(x) + 0.5 * float(fw)
        cy_px = float(y) + 0.5 * float(fh)
        cx_norm = max(-1.0, min(1.0, (cx_px / float(small_w)) * 2.0 - 1.0))
        cy_norm = max(-1.0, min(1.0, (cy_px / float(small_h)) * 2.0 - 1.0))
        return FaceDetection(
            cx_norm=cx_norm,
            cy_norm=cy_norm,
            w_norm=min(1.0, float(fw) / float(small_w)),
            h_norm=min(1.0, float(fh) / float(small_h)),
        )


def _soft_deadzone(val: float, dz: float) -> float:
    """Apply continuous soft deadzone in [-1, 1] so center jitter outputs 0.0 without edge jumps."""
    av = abs(val)
    if av <= dz:
        return 0.0
    denom = max(1e-6, 1.0 - dz)
    return math.copysign((av - dz) / denom, val)


class FaceTracker:
    """Polls Reachy Mini camera at low Hz and exposes eye-in-head smoothed gaze targets."""

    def __init__(
        self,
        robot: Optional[RobotInterface] = None,
        *,
        enabled: bool = True,
        poll_hz: float = 6.0,
        max_yaw_deg: float = 28.0,
        max_pitch_deg: float = 15.0,
        ema_alpha: float = 0.35,
        deadzone_norm: float = 0.12,
        yaw_gain_deg: float = 9.0,
        pitch_gain_deg: float = 5.5,
        max_step_yaw_deg: float = 6.0,
        max_step_pitch_deg: float = 4.0,
        hold_sec: float = 2.0,
        decay_sec: float = 3.0,
        reappear_sec: float = 15.0,
        detector: Optional[Callable[[np.ndarray], Optional[FaceDetection]]] = None,
    ) -> None:
        self.robot = robot
        self.poll_hz = max(1.0, float(poll_hz))
        self.max_yaw_deg = float(max_yaw_deg)
        self.max_pitch_deg = float(max_pitch_deg)
        self.ema_alpha = max(0.05, min(1.0, float(ema_alpha)))
        self.deadzone_norm = max(0.0, min(0.9, float(deadzone_norm)))
        self.yaw_gain_deg = max(0.5, float(yaw_gain_deg))
        self.pitch_gain_deg = max(0.5, float(pitch_gain_deg))
        self.max_step_yaw_deg = max(0.5, float(max_step_yaw_deg))
        self.max_step_pitch_deg = max(0.5, float(max_step_pitch_deg))
        self.hold_sec = max(0.0, float(hold_sec))
        self.decay_sec = max(0.1, float(decay_sec))
        self.reappear_sec = max(0.0, float(reappear_sec))

        self._custom_detector = detector is not None
        self._opencv_detector = _OpenCVFaceDetector() if detector is None else None
        self._detector: Callable[[np.ndarray], Optional[FaceDetection]] = (
            detector if detector is not None else self._opencv_detector
        )

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._enabled = bool(enabled)
        self._running = False
        self._camera_available = False
        self._face_visible = False
        self._had_non_face_frame = False
        self._face_appeared_pending = False
        self._started_mono: Optional[float] = None
        self._last_seen_mono: Optional[float] = None

        self._err_x_ema = 0.0
        self._err_y_ema = 0.0
        self._target_yaw_deg = 0.0
        self._target_pitch_deg = 0.0
        self._tracking_weight = 0.0

    def is_backend_available(self) -> bool:
        if self._custom_detector:
            return True
        assert self._opencv_detector is not None
        return self._opencv_detector._ensure_loaded()

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._stop_event.clear()
            self._running = True
            self._started_mono = time.monotonic()
            self._thread = threading.Thread(
                target=self._poll_loop,
                name="FaceTracker",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            thread = self._thread
            self._running = False
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)
            if not self._enabled:
                self._face_visible = False
                self._tracking_weight = 0.0
                self._err_x_ema = 0.0
                self._err_y_ema = 0.0
                self._target_yaw_deg = 0.0
                self._target_pitch_deg = 0.0
                self._face_appeared_pending = False
            elif self._started_mono is None:
                self._started_mono = time.monotonic()

    def _update_decay_locked(self, now_m: float) -> None:
        if self._face_visible:
            self._tracking_weight = 1.0
            return
        if self._last_seen_mono is None:
            self._tracking_weight = 0.0
            self._err_x_ema = 0.0
            self._err_y_ema = 0.0
            self._target_yaw_deg = 0.0
            self._target_pitch_deg = 0.0
            return

        lost_for = max(0.0, now_m - self._last_seen_mono)
        if lost_for <= self.hold_sec:
            self._tracking_weight = 1.0
            return

        decay_progress = (lost_for - self.hold_sec) / self.decay_sec
        if decay_progress >= 1.0:
            self._tracking_weight = 0.0
            self._err_x_ema = 0.0
            self._err_y_ema = 0.0
            self._target_yaw_deg = 0.0
            self._target_pitch_deg = 0.0
        else:
            factor = max(0.0, 1.0 - decay_progress)
            self._tracking_weight = factor

    def process_frame(
        self,
        frame: Optional[np.ndarray],
        now_mono: Optional[float] = None,
    ) -> Optional[FaceDetection]:
        """Process a single BGR frame and update smoothed gaze targets."""
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if not self._enabled:
                return None
            if self._started_mono is None:
                self._started_mono = now_m
            if frame is None:
                self._camera_available = False
                self._face_visible = False
                self._update_decay_locked(now_m)
                return None
            self._camera_available = True

        detection = self._detector(frame)

        with self._lock:
            if not self._enabled:
                return None

            if detection is not None:
                was_visible = self._face_visible
                absent_long_enough = (
                    self._last_seen_mono is not None and (now_m - self._last_seen_mono) >= self.reappear_sec
                )
                first_sight_after_empty = self._last_seen_mono is None and self._had_non_face_frame
                if not was_visible and (absent_long_enough or first_sight_after_empty):
                    self._face_appeared_pending = True

                err_x = _soft_deadzone(float(detection.cx_norm), self.deadzone_norm)
                err_y = _soft_deadzone(float(detection.cy_norm), self.deadzone_norm)

                if not was_visible or self._tracking_weight <= 0.05 or self._last_seen_mono is None:
                    self._err_x_ema = err_x
                    self._err_y_ema = err_y
                else:
                    a = self.ema_alpha
                    self._err_x_ema = a * err_x + (1.0 - a) * self._err_x_ema
                    self._err_y_ema = a * err_y + (1.0 - a) * self._err_y_ema

                # Eye-in-head incremental update: hold current angle when centered in soft deadzone.
                if err_x == 0.0:
                    delta_yaw = 0.0
                else:
                    delta_yaw = max(-self.max_step_yaw_deg, min(self.max_step_yaw_deg, -self._err_x_ema * self.yaw_gain_deg))
                if err_y == 0.0:
                    delta_pitch = 0.0
                else:
                    delta_pitch = max(-self.max_step_pitch_deg, min(self.max_step_pitch_deg, self._err_y_ema * self.pitch_gain_deg))

                self._target_yaw_deg = max(-self.max_yaw_deg, min(self.max_yaw_deg, self._target_yaw_deg + delta_yaw))
                self._target_pitch_deg = max(-self.max_pitch_deg, min(self.max_pitch_deg, self._target_pitch_deg + delta_pitch))

                self._face_visible = True
                self._tracking_weight = 1.0
                self._last_seen_mono = now_m
                return detection

            self._face_visible = False
            self._had_non_face_frame = True
            self._update_decay_locked(now_m)
            return None

    def get_gaze_target(self, now_mono: Optional[float] = None) -> tuple[float, float, float]:
        """Return (yaw_deg, pitch_deg, weight in [0, 1]) for blending into IdleBreathingMove."""
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if not self._enabled or not self._camera_available:
                return 0.0, 0.0, 0.0
            self._update_decay_locked(now_m)
            return (
                float(self._target_yaw_deg),
                float(self._target_pitch_deg),
                float(self._tracking_weight),
            )

    def consume_face_appeared(self) -> bool:
        """Atomically return and clear whether a face just appeared after absence."""
        with self._lock:
            pending = self._face_appeared_pending
            self._face_appeared_pending = False
            return pending

    def seconds_since_face_seen(self, now_mono: Optional[float] = None) -> Optional[float]:
        """Seconds since a face was last detected (None if tracking off or camera unavailable)."""
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if not self._enabled or not self._camera_available:
                return None
            if self._face_visible:
                return 0.0
            ref = self._last_seen_mono if self._last_seen_mono is not None else self._started_mono
            if ref is None:
                return None
            return max(0.0, now_m - ref)

    def get_status(self, now_mono: Optional[float] = None) -> dict[str, Any]:
        """Return live telemetry snapshot for Admin Panel and diagnostics."""
        now_m = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._enabled and self._camera_available:
                self._update_decay_locked(now_m)
            sec_since = None
            if self._enabled and self._camera_available:
                if self._face_visible:
                    sec_since = 0.0
                else:
                    ref = self._last_seen_mono if self._last_seen_mono is not None else self._started_mono
                    if ref is not None:
                        sec_since = round(max(0.0, now_m - ref), 1)
            return {
                "enabled": self._enabled,
                "running": self._running,
                "backend_available": self.is_backend_available(),
                "camera_available": self._camera_available,
                "face_visible": self._face_visible,
                "target_yaw_deg": round(self._target_yaw_deg, 1),
                "target_pitch_deg": round(self._target_pitch_deg, 1),
                "tracking_weight": round(self._tracking_weight, 2),
                "seconds_since_seen": sec_since,
            }

    def _poll_loop(self) -> None:
        period = 1.0 / self.poll_hz
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            with self._lock:
                enabled = self._enabled
            if enabled and self.robot is not None:
                try:
                    frame = self.robot.get_camera_frame()
                    self.process_frame(frame, now_mono=t0)
                except Exception as exc:
                    logger.debug("FaceTracker poll failed: %s", exc)
            elapsed = time.monotonic() - t0
            sleep_for = max(0.02, period - elapsed)
            self._stop_event.wait(timeout=sleep_for)
