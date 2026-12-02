"""Robot abstraction supporting physical/sim Reachy Mini and MacBook fallback."""

from __future__ import annotations

import logging
import queue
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

    def get_doa(self) -> Optional[float]:
        """Return speech Direction-of-Arrival in radians if supported."""
        return None


class ReachyMiniRobot(RobotInterface):
    """Controls Reachy Mini (physical, --sim, or ReachyMiniApp host) via reachy_mini SDK."""

    def __init__(self, media_backend: str = "default", external_mini: Any = None) -> None:
        self.media_backend = media_backend
        self._external_mini = external_mini
        self._owns_mini = external_mini is None
        self._mini = None
        self._motor_lock = threading.Lock()
        self._in_rate: int = 16000
        self._out_rate: int = 16000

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
        self._in_rate = int(self._mini.media.get_input_audio_samplerate())
        self._out_rate = int(self._mini.media.get_output_audio_samplerate())
        logger.info("Reachy Mini ready (mic=%d Hz, speaker=%d Hz).", self._in_rate, self._out_rate)
        self.gesture("calm_idle")

    def close(self) -> None:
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
        if self._mini is None:
            return None
        samples = self._mini.media.get_audio_sample()
        if samples is None or len(samples) == 0:
            return None
        return resample_audio(samples, self._in_rate, 16000)

    def play_audio(self, samples: np.ndarray, sample_rate: int) -> None:
        if self._mini is None or len(samples) == 0:
            return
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

    def get_doa(self) -> Optional[float]:
        if self._mini is None:
            return None
        try:
            res = self._mini.media.get_DoA()
            if res is None:
                return None
            doa, detected = res
            return float(doa) if detected else None
        except Exception:
            return None


class DesktopFallbackRobot(RobotInterface):
    """MacBook mic/speaker fallback (--no-robot) for testing without Reachy Mini."""

    def __init__(self, sample_rate: int = 16000, blocksize: int = 512) -> None:
        self.sample_rate = sample_rate
        self.blocksize = blocksize
        self._audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self._stream = None
        self._out_rate: Optional[int] = None

    def connect(self) -> None:
        import sounddevice as sd

        def _callback(indata, frames, time_info, status):  # noqa: ARG001
            chunk = np.asarray(indata[:, 0], dtype=np.float32).copy()
            try:
                self._audio_q.put_nowait(chunk)
            except queue.Full:
                pass

        try:
            out_idx = sd.default.device[1]
            if out_idx is not None and int(out_idx) >= 0:
                out_info = sd.query_devices(int(out_idx))
                sr = int(float(out_info.get("default_samplerate", 0)))
                if sr > 0:
                    self._out_rate = sr
        except Exception:
            self._out_rate = None

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=self.blocksize,
            callback=_callback,
        )
        self._stream.start()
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
        sd.play(audio, samplerate=play_rate, blocking=True)

    def play_wav(self, wav_path: Path) -> None:
        import soundfile as sf

        if not wav_path.exists():
            return
        data, sr = sf.read(str(wav_path), dtype="float32")
        self.play_audio(data, int(sr))

    def gesture(self, name: str, doa_rad: Optional[float] = None) -> None:
        logger.info("[Gesture -> %s%s]", name, f", doa={doa_rad:.2f}" if doa_rad is not None else "")
