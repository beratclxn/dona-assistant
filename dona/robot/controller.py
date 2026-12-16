"""Robot abstraction supporting physical/sim Reachy Mini and host desktop audio fallback."""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Optional

import numpy as np
from scipy.signal import resample_poly

from dona.robot.gestures import perform_gesture

logger = logging.getLogger(__name__)


def _to_mono_float32(samples: np.ndarray) -> np.ndarray:
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=-1)
    return np.ascontiguousarray(arr, dtype=np.float32)


def resample_audio(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample 1D float32 audio cleanly between sample rates."""
    mono = _to_mono_float32(samples)
    if src_rate == dst_rate or len(mono) == 0:
        return mono
    gcd = int(np.gcd(src_rate, dst_rate))
    up = dst_rate // gcd
    down = src_rate // gcd
    return np.asarray(resample_poly(mono, up, down), dtype=np.float32)


class RobotInterface(ABC):
    """Unified audio + gesture interface for Reachy Mini or desktop fallback."""

    @abstractmethod
    def connect(self) -> None:
        """Open hardware/audio streams."""

    @abstractmethod
    def close(self) -> None:
        """Close hardware/audio streams cleanly."""

    @abstractmethod
    def read_mic_16k(self) -> Optional[np.ndarray]:
        """Read next available mic chunk resampled to 16 kHz mono float32."""

    @abstractmethod
    def play_audio(self, samples: np.ndarray, sample_rate: int) -> None:
        """Play float32 audio array at given sample rate (blocking for duration)."""

    @abstractmethod
    def play_wav(self, wav_path: Path) -> None:
        """Play a pre-generated .wav file cleanly."""

    @abstractmethod
    def gesture(self, name: str, doa_rad: Optional[float] = None) -> None:
        """Trigger a Dona head/antenna expression."""

    def play_move(
        self,
        move: Any,
        initial_goto_duration: float = 1.0,
        play_frequency: float = 100.0,
        sound: bool = False,
    ) -> bool:
        """Play a Reachy Mini Move / RecordedMove object (blocking until done or cancelled)."""
        return False

    def cancel_move(self, stop_audio: bool = False) -> None:
        """Cancel any currently running Move playback."""
        return None

    def get_doa(self) -> Optional[float]:
        """Return speech Direction-of-Arrival in radians if supported."""
        return None

    def set_pose(
        self,
        pitch: float = 0.0,
        yaw: float = 0.0,
        roll: float = 0.0,
        left_ant: float = 8.0,
        right_ant: float = 8.0,
        duration: float = 0.35,
    ) -> bool:
        """Directly position head and antennas in degrees (returns True if supported)."""
        return False

    def wake_up(self) -> bool:
        return False

    def goto_sleep(self) -> bool:
        return False

    def get_camera_jpeg(self) -> Optional[bytes]:
        return None

    def get_camera_frame(self) -> Optional[np.ndarray]:
        """Return the latest BGR camera frame (H, W, 3) if available."""
        return None

    def get_audio_source_name(self) -> str:
        return "desktop_mic"

    def get_robot_status(self) -> dict[str, Any]:
        return {
            "connected": False,
            "mic_source": self.get_audio_source_name(),
            "fallback_active": False,
            "doa_rad": None,
            "has_camera": False,
            "pose": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0, "left_ant": 8.0, "right_ant": 8.0},
        }


def _is_simulated_reachy(mini: Any) -> bool:
    """Return True only when the connected Reachy Mini daemon reports simulation mode."""
    client = getattr(mini, "client", None)
    if client is None or not hasattr(client, "get_status"):
        return False
    try:
        status = client.get_status()
    except Exception:
        return False
    return bool(getattr(status, "simulation_enabled", False) or getattr(status, "mockup_sim_enabled", False))


def _sample_reachy_max_abs(media: Any, attempts: int = 15, sleep_sec: float = 0.04) -> float:
    """Sample Reachy Mini audio frames briefly and return peak absolute amplitude."""
    max_abs = 0.0
    for _ in range(attempts):
        sample = media.get_audio_sample()
        if sample is not None and len(sample) > 0:
            val = float(np.max(np.abs(sample)))
            if val > max_abs:
                max_abs = val
            if max_abs >= 1e-4:
                return max_abs
        time.sleep(sleep_sec)
    return max_abs


def _open_host_mic_stream(
    audio_q: queue.Queue[np.ndarray],
    sample_rate: int = 16000,
    blocksize: int = 512,
    device: Optional[int] = None,
) -> Any:
    """Open a mono float32 sounddevice InputStream pushing chunks into audio_q."""
    import sounddevice as sd

    def _callback(indata, frames, time_info, status):  # noqa: ARG001
        chunk = np.asarray(indata[:, 0], dtype=np.float32).copy()
        try:
            audio_q.put_nowait(chunk)
        except queue.Full:
            pass

    stream = sd.InputStream(
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        blocksize=blocksize,
        device=device,
        callback=_callback,
    )
    stream.start()
    return stream


class ReachyMiniRobot(RobotInterface):
    """Controls Reachy Mini (physical, --sim, or ReachyMiniApp host) via reachy_mini SDK."""

    def __init__(self, media_backend: str = "default", external_mini: Any = None) -> None:
        self.media_backend = media_backend
        self._external_mini = external_mini
        self._owns_mini = external_mini is None
        self._mini = None
        self._motor_lock = threading.Lock()
        self._audio_lock = threading.Lock()
        self._in_rate: int = 16000
        self._out_rate: int = 16000
        self._fallback_mic_stream = None
        self._fallback_mic_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self._mic_source_name: str = "Reachy Mini Audio"
        self._is_simulated: bool = False
        self._last_doa_rad: Optional[float] = None
        self._last_pose: dict[str, float] = {
            "pitch": 0.0,
            "yaw": 0.0,
            "roll": 0.0,
            "left_ant": 8.0,
            "right_ant": 8.0,
        }

    def connect(self) -> None:
        if self._owns_mini:
            try:
                import gstreamer_libs  # type: ignore

                gstreamer_libs.setup_python_environment()
            except Exception:
                pass
            from reachy_mini import ReachyMini

            logger.info("Connecting to Reachy Mini daemon (media_backend=%s)...", self.media_backend)
            self._mini = ReachyMini(media_backend=self.media_backend)
            self._mini.__enter__()
        else:
            logger.info("Attaching to host-managed ReachyMini instance...")
            self._mini = self._external_mini

        self._mini.media.start_recording()
        self._mini.media.start_playing()
        self._is_simulated = _is_simulated_reachy(self._mini)
        self._recover_macos_silent_mic()
        self._in_rate = int(self._mini.media.get_input_audio_samplerate())
        self._out_rate = int(self._mini.media.get_output_audio_samplerate())
        logger.info(
            "Reachy Mini ready (mic=%s @ %d Hz, speaker=%d Hz, simulated=%s).",
            self._mic_source_name,
            self._in_rate,
            self._out_rate,
            self._is_simulated,
        )
        self.gesture("calm_idle")

    def _start_host_mic_fallback(self) -> bool:
        try:
            import sounddevice as sd

            devices = sd.query_devices()
            chosen_idx: Optional[int] = None
            chosen_name = "default"
            default_in = sd.default.device[0] if sd.default.device else None
            if default_in is not None and int(default_in) >= 0:
                info = sd.query_devices(int(default_in))
                if int(info.get("max_input_channels", 0)) > 0 and "reachy" not in str(info.get("name", "")).lower():
                    chosen_idx = int(default_in)
                    chosen_name = str(info.get("name", "default"))

            if chosen_idx is None:
                for idx, info in enumerate(devices):
                    if int(info.get("max_input_channels", 0)) > 0 and "reachy" not in str(info.get("name", "")).lower():
                        chosen_idx = idx
                        chosen_name = str(info.get("name", f"device {idx}"))
                        break

            if chosen_idx is None:
                return False

            self._fallback_mic_stream = _open_host_mic_stream(
                self._fallback_mic_q,
                sample_rate=16000,
                blocksize=512,
                device=chosen_idx,
            )
            self._mic_source_name = f"{chosen_name} (fallback)"
            logger.warning("Using host microphone fallback: %s (index=%d) @ 16000 Hz.", chosen_name, chosen_idx)
            return True
        except Exception as exc:
            logger.warning("Host microphone fallback failed: %s", exc)
            return False

    def _recover_macos_silent_mic(self) -> None:
        if sys.platform != "darwin" or self._mini is None:
            return
        media = getattr(self._mini, "media", None)
        if media is None or not hasattr(media, "get_audio_sample"):
            return

        if not self._is_simulated:
            # Always keep Reachy Mini's own microphone on physical robots; never switch to host mic.
            if _sample_reachy_max_abs(media) < 1e-4:
                logger.warning(
                    "Physical Reachy Mini microphone initially returned digital silence (0.0); keeping "
                    "Reachy Mini Audio active (host microphone fallback is disabled for physical robots). "
                    "Check Reachy Mini Control microphone volume and macOS microphone permissions if speech "
                    "is not detected."
                )
            return

        if _sample_reachy_max_abs(media) >= 1e-4:
            return

        logger.warning(
            "Simulated Reachy Mini microphone returned digital silence (0.0); falling back to host microphone."
        )
        self._start_host_mic_fallback()

    def close(self) -> None:
        if self._fallback_mic_stream is not None:
            try:
                self._fallback_mic_stream.stop()
                self._fallback_mic_stream.close()
            except Exception:
                pass
            self._fallback_mic_stream = None
        if self._mini is None:
            return
        try:
            self.gesture("calm_idle")
        except Exception:
            pass
        for fn_name in ("stop_recording", "stop_playing"):
            try:
                getattr(self._mini.media, fn_name)()
            except Exception:
                pass
        if self._owns_mini:
            try:
                self._mini.__exit__(None, None, None)
            except Exception:
                pass
        self._mini = None

    def read_mic_16k(self) -> Optional[np.ndarray]:
        if self._fallback_mic_stream is not None:
            try:
                return self._fallback_mic_q.get(timeout=0.05)
            except queue.Empty:
                return None
        if self._mini is None:
            return None
        samples = self._mini.media.get_audio_sample()
        if samples is None or len(samples) == 0:
            return None
        return resample_audio(samples, self._in_rate, 16000)

    def play_audio(self, samples: np.ndarray, sample_rate: int) -> None:
        if self._mini is None or len(samples) == 0:
            return
        with self._audio_lock:
            out = resample_audio(samples, sample_rate, self._out_rate)
            self._mini.media.push_audio_sample(out)
            # Sleep for chunk duration so VAD doesn't unmute prematurely
            time.sleep(len(out) / float(self._out_rate))

    def play_wav(self, wav_path: Path) -> None:
        if self._mini is None or not wav_path.exists():
            return
        import soundfile as sf

        data, sr = sf.read(str(wav_path), dtype="float32")
        self.play_audio(data, int(sr))

    def gesture(self, name: str, doa_rad: Optional[float] = None) -> None:
        if self._mini is None:
            return
        with self._motor_lock:
            perform_gesture(self._mini, name, doa_rad=doa_rad)

    def play_move(
        self,
        move: Any,
        initial_goto_duration: float = 1.0,
        play_frequency: float = 100.0,
        sound: bool = False,
    ) -> bool:
        if self._mini is None:
            return False
        try:
            with self._motor_lock:
                self._mini.play_move(
                    move,
                    play_frequency=float(play_frequency),
                    initial_goto_duration=float(initial_goto_duration),
                    sound=bool(sound),
                )
            return True
        except Exception as exc:
            logger.warning("Reachy Mini play_move failed: %s", exc)
            return False

    def cancel_move(self, stop_audio: bool = False) -> None:
        if self._mini is None:
            return
        try:
            if stop_audio and hasattr(self._mini, "cancel_move"):
                self._mini.cancel_move()
            else:
                # Signal the playback loop to exit without stopping active TTS audio.
                self._mini._move_cancelled = True
        except Exception as exc:
            logger.debug("cancel_move failed: %s", exc)

    def get_doa(self) -> Optional[float]:
        if self._mini is None:
            return None
        try:
            res = self._mini.media.get_DoA()
            if res is None:
                return None
            doa, detected = res
            if detected:
                self._last_doa_rad = float(doa)
                return self._last_doa_rad
            return None
        except Exception:
            return None

    def set_pose(
        self,
        pitch: float = 0.0,
        yaw: float = 0.0,
        roll: float = 0.0,
        left_ant: float = 8.0,
        right_ant: float = 8.0,
        duration: float = 0.35,
    ) -> bool:
        if self._mini is None:
            return False
        try:
            from reachy_mini.utils import create_head_pose

            with self._motor_lock:
                self._mini.goto_target(
                    head=create_head_pose(pitch=pitch, yaw=yaw, roll=roll, degrees=True),
                    antennas=np.deg2rad([left_ant, right_ant]),
                    duration=max(0.1, float(duration)),
                    method="minjerk",
                )
            self._last_pose = {
                "pitch": round(float(pitch), 1),
                "yaw": round(float(yaw), 1),
                "roll": round(float(roll), 1),
                "left_ant": round(float(left_ant), 1),
                "right_ant": round(float(right_ant), 1),
            }
            return True
        except Exception as exc:
            logger.debug("set_pose failed: %s", exc)
            return False

    def wake_up(self) -> bool:
        if self._mini is None or not hasattr(self._mini, "wake_up"):
            return False
        try:
            with self._motor_lock:
                self._mini.wake_up()
            return True
        except Exception as exc:
            logger.debug("wake_up failed: %s", exc)
            return False

    def goto_sleep(self) -> bool:
        if self._mini is None or not hasattr(self._mini, "goto_sleep"):
            return False
        try:
            with self._motor_lock:
                self._mini.goto_sleep()
            return True
        except Exception as exc:
            logger.debug("goto_sleep failed: %s", exc)
            return False

    def get_camera_jpeg(self) -> Optional[bytes]:
        if self._mini is None:
            return None
        media = getattr(self._mini, "media", None)
        if media is None or not hasattr(media, "get_frame_jpeg"):
            return None
        if hasattr(media, "camera") and getattr(media, "camera", None) is None:
            return None
        try:
            data = media.get_frame_jpeg()
            return bytes(data) if data else None
        except Exception:
            return None

    def get_camera_frame(self) -> Optional[np.ndarray]:
        if self._mini is None:
            return None
        media = getattr(self._mini, "media", None)
        if media is None or not hasattr(media, "get_frame"):
            return None
        if hasattr(media, "camera") and getattr(media, "camera", None) is None:
            return None
        try:
            frame = media.get_frame()
            return np.asarray(frame) if frame is not None else None
        except Exception:
            return None

    def get_audio_source_name(self) -> str:
        return self._mic_source_name

    def get_robot_status(self) -> dict[str, Any]:
        media = getattr(self._mini, "media", None) if self._mini is not None else None
        return {
            "connected": self._mini is not None,
            "mic_source": self._mic_source_name,
            "fallback_active": self._fallback_mic_stream is not None,
            "simulation_mode": self._is_simulated,
            "doa_rad": self._last_doa_rad,
            "has_camera": bool(media is not None and hasattr(media, "get_frame_jpeg")),
            "pose": dict(self._last_pose),
        }


class DesktopFallbackRobot(RobotInterface):
    """Host desktop microphone/speaker fallback (--no-robot) for testing without Reachy Mini."""

    def __init__(self, sample_rate: int = 16000, blocksize: int = 512) -> None:
        self.sample_rate = sample_rate
        self.blocksize = blocksize
        self._audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self._stream = None
        self._play_lock = threading.Lock()
        self._out_rate: Optional[int] = None
        self._last_pose: dict[str, float] = {
            "pitch": 0.0,
            "yaw": 0.0,
            "roll": 0.0,
            "left_ant": 8.0,
            "right_ant": 8.0,
        }

    def connect(self) -> None:
        import sounddevice as sd

        try:
            out_idx = sd.default.device[1]
            if out_idx is not None and int(out_idx) >= 0:
                out_info = sd.query_devices(int(out_idx))
                sr = int(float(out_info.get("default_samplerate", 0)))
                if sr > 0:
                    self._out_rate = sr
        except Exception:
            self._out_rate = None

        self._stream = _open_host_mic_stream(
            self._audio_q,
            sample_rate=self.sample_rate,
            blocksize=self.blocksize,
        )
        logger.info(
            "Desktop fallback audio started (mic=%d Hz, speaker=%s Hz).",
            self.sample_rate,
            self._out_rate or "native",
        )

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def read_mic_16k(self) -> Optional[np.ndarray]:
        try:
            return self._audio_q.get(timeout=0.05)
        except queue.Empty:
            return None

    def play_audio(self, samples: np.ndarray, sample_rate: int) -> None:
        import sounddevice as sd

        mono = _to_mono_float32(samples)
        if len(mono) == 0:
            return
        play_rate = self._out_rate if (self._out_rate and self._out_rate != sample_rate) else sample_rate
        audio = resample_audio(mono, sample_rate, play_rate) if play_rate != sample_rate else mono
        # Serialize host playback and use an isolated OutputStream instead of global sd.play();
        # concurrent sd.play() calls from filler + TTS threads crash PortAudio on Windows (0xc0000005).
        with self._play_lock:
            with sd.OutputStream(samplerate=play_rate, channels=1, dtype="float32") as out:
                out.write(np.ascontiguousarray(audio, dtype=np.float32))

    def play_wav(self, wav_path: Path) -> None:
        import soundfile as sf

        if not wav_path.exists():
            return
        data, sr = sf.read(str(wav_path), dtype="float32")
        self.play_audio(data, int(sr))

    def gesture(self, name: str, doa_rad: Optional[float] = None) -> None:
        logger.info("[Gesture -> %s%s]", name, f", doa={doa_rad:.2f}" if doa_rad is not None else "")

    def play_move(
        self,
        move: Any,
        initial_goto_duration: float = 1.0,  # noqa: ARG002
        play_frequency: float = 100.0,  # noqa: ARG002
        sound: bool = False,  # noqa: ARG002
    ) -> bool:
        desc = getattr(move, "description", type(move).__name__)
        dur = getattr(move, "duration", 0.0)
        logger.info("[Desktop Move -> %s (duration=%.2fs)]", desc, float(dur))
        return True

    def cancel_move(self, stop_audio: bool = False) -> None:  # noqa: ARG002
        return None

    def set_pose(
        self,
        pitch: float = 0.0,
        yaw: float = 0.0,
        roll: float = 0.0,
        left_ant: float = 8.0,
        right_ant: float = 8.0,
        duration: float = 0.35,  # noqa: ARG002
    ) -> bool:
        self._last_pose = {
            "pitch": round(float(pitch), 1),
            "yaw": round(float(yaw), 1),
            "roll": round(float(roll), 1),
            "left_ant": round(float(left_ant), 1),
            "right_ant": round(float(right_ant), 1),
        }
        logger.info("[Desktop Pose -> %s]", self._last_pose)
        return True

    def get_audio_source_name(self) -> str:
        return "Host Microphone (Desktop)"

    def get_robot_status(self) -> dict[str, Any]:
        return {
            "connected": self._stream is not None,
            "mic_source": self.get_audio_source_name(),
            "fallback_active": False,
            "doa_rad": None,
            "has_camera": False,
            "pose": dict(self._last_pose),
        }
