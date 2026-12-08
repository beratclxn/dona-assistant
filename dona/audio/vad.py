"""Pure-NumPy adaptive energy Voice Activity Detector (16 kHz mono float32)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time
from typing import Any, Optional

import numpy as np


@dataclass
class VADEvent:
    """Result emitted when processing a microphone chunk."""

    speech_started: bool = False
    utterance_audio: Optional[np.ndarray] = None


class EnergyVAD:
    """Lightweight adaptive RMS VAD with pre-roll and echo-mute window."""

    def __init__(
        self,
        sample_rate: int = 16000,
        end_silence_sec: float = 0.85,
        max_utterance_sec: float = 15.0,
        min_utterance_sec: float = 0.35,
        pre_roll_sec: float = 0.30,
        base_threshold: float = 0.014,
        snr_multiplier: float = 2.6,
    ) -> None:
        self.sample_rate = sample_rate
        self.end_silence_sec = end_silence_sec
        self.max_utterance_sec = max_utterance_sec
        self.min_utterance_sec = min_utterance_sec
        self.pre_roll_samples = int(pre_roll_sec * sample_rate)
        self.base_threshold = base_threshold
        self.snr_multiplier = snr_multiplier

        self._noise_floor: float = 0.004
        self._in_speech: bool = False
        self._pre_roll: deque[np.ndarray] = deque()
        self._pre_roll_len: int = 0
        self._utterance_chunks: list[np.ndarray] = []
        self._utterance_samples: int = 0
        self._last_voice_time: float = 0.0
        self._mute_until: float = 0.0
        self._last_rms: float = 0.0
        self._last_threshold: float = base_threshold
        self._user_muted: bool = False

    def set_user_muted(self, muted: bool) -> None:
        self._user_muted = bool(muted)
        if self._user_muted:
            self.reset_utterance()

    def status_dict(self) -> dict[str, Any]:
        return {
            "rms": round(self._last_rms, 5),
            "noise_floor": round(self._noise_floor, 5),
            "threshold": round(self._last_threshold, 5),
            "in_speech": self._in_speech,
            "speaking_muted": time.monotonic() < self._mute_until,
            "user_muted": self._user_muted,
        }

    def mute_for(self, seconds: float) -> None:
        """Prevent Dona from hearing her own speaker output."""
        self._mute_until = max(self._mute_until, time.monotonic() + seconds)
        self.reset_utterance()

    def set_speaking(self, speaking: bool, tail_sec: float = 0.35) -> None:
        if speaking:
            self._mute_until = float("inf")
            self.reset_utterance()
        else:
            self._mute_until = time.monotonic() + tail_sec

    def reset_utterance(self) -> None:
        self._in_speech = False
        self._utterance_chunks.clear()
        self._utterance_samples = 0

    def process_chunk(self, chunk: np.ndarray) -> VADEvent:
        """Consume a 16 kHz mono float32 chunk and emit start/complete events."""
        now = time.monotonic()
        audio = np.asarray(chunk, dtype=np.float32)
        if len(audio) == 0:
            return VADEvent()

        rms = float(np.sqrt(np.mean(np.square(audio)) + 1e-12))
        threshold = max(self.base_threshold, self._noise_floor * self.snr_multiplier)
        self._last_rms = rms
        self._last_threshold = threshold

        if self._user_muted or now < self._mute_until:
            return VADEvent()

        is_voice = rms >= threshold

        if not self._in_speech:
            # Update pre-roll ring buffer
            self._pre_roll.append(audio)
            self._pre_roll_len += len(audio)
            while self._pre_roll_len > self.pre_roll_samples and self._pre_roll:
                dropped = self._pre_roll.popleft()
                self._pre_roll_len -= len(dropped)

            if is_voice:
                self._in_speech = True
                self._utterance_chunks = list(self._pre_roll)
                self._utterance_samples = sum(len(c) for c in self._utterance_chunks)
                self._last_voice_time = now
                self._pre_roll.clear()
                self._pre_roll_len = 0
                return VADEvent(speech_started=True)

            # Adapt noise floor slowly during silence
            self._noise_floor = 0.95 * self._noise_floor + 0.05 * rms
            return VADEvent()

        # Currently inside speech
        self._utterance_chunks.append(audio)
        self._utterance_samples += len(audio)
        if is_voice:
            self._last_voice_time = now

        utterance_sec = self._utterance_samples / float(self.sample_rate)
        silence_sec = now - self._last_voice_time

        if silence_sec >= self.end_silence_sec or utterance_sec >= self.max_utterance_sec:
            full = np.concatenate(self._utterance_chunks) if self._utterance_chunks else np.empty(0, dtype=np.float32)
            self.reset_utterance()
            if len(full) / float(self.sample_rate) >= self.min_utterance_sec:
                return VADEvent(utterance_audio=full)

        return VADEvent()
