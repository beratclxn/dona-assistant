"""Wake-word gating ('Dona') with natural follow-up conversation window."""

from __future__ import annotations

from dataclasses import dataclass
import re
import threading
import time
from typing import Any, Iterable, Optional

CANONICAL_WAKE_WORDS: tuple[str, ...] = ("dona", "donna", "doña")
DEFAULT_WAKE_WORDS: tuple[str, ...] = (
    "dona",
    "donna",
    "doña",
    "donah",
    "donnah",
    "lona",
    "nona",
    "dora",
    "dana",
    "duna",
    "donor",
    "donner",
    "bona",
    "bola",
    "dola",
    "tona",
    "dorna",
    "dono",
)

_GREETING_PREFIX = r"(?:(?:hey|hi|hello|ok|okay|yo|oh|well|excuse\s+me|um|uh)[\s,.!?…-]+)*"
_SLEEP_PHRASES = (
    "go to sleep",
    "stop listening",
    "never mind",
    "nevermind",
    "bye dona",
    "bye donna",
    "goodbye dona",
    "goodnight dona",
)


@dataclass(frozen=True)
class WakeDecision:
    """Decision returned by WakeWordGate.check()."""

    accepted: bool
    cleaned_text: str
    wake_only: bool
    reason: str  # disabled | wake_word | followup_window | no_wake_word


def is_sleep_phrase(text: str) -> bool:
    low = text.strip().lower()
    return any(p in low for p in _SLEEP_PHRASES)


class WakeWordGate:
    """Requires saying 'Dona' to wake; strict single-turn by default."""

    def __init__(
        self,
        wake_words: Iterable[str] = DEFAULT_WAKE_WORDS,
        enabled: bool = True,
        conversation_window_sec: float = 0.0,
        wake_only_window_sec: float = 10.0,
    ) -> None:
        cleaned_words = tuple(w.strip().lower() for w in wake_words if w.strip())
        self.wake_words = cleaned_words or DEFAULT_WAKE_WORDS
        self.enabled = enabled
        self.conversation_window_sec = max(0.0, float(conversation_window_sec))
        self.wake_only_window_sec = max(1.0, float(wake_only_window_sec))
        self._lock = threading.Lock()
        self._awake_until_mono: float = 0.0

        escaped = "|".join(re.escape(w) for w in self.wake_words)
        self._leading_re = re.compile(
            rf"^\s*[\"'“”‘’.,…-]*\s*{_GREETING_PREFIX}(?:{escaped})(?=$|[\s,!?.:;—\"'”’-])[\s,!?.:;—\"'”’-]*",
            re.IGNORECASE,
        )
        canonical_active = [w for w in CANONICAL_WAKE_WORDS if w in self.wake_words]
        self._trailing_re = (
            re.compile(
                rf"(?:,\s*|\s+)(?:{'|'.join(re.escape(w) for w in canonical_active)})\s*[.!?\"'”’]*\s*$",
                re.IGNORECASE,
            )
            if canonical_active
            else None
        )

    def mark_active(self, now_mono: Optional[float] = None, duration_sec: Optional[float] = None) -> None:
        now_m = time.monotonic() if now_mono is None else now_mono
        dur = self.conversation_window_sec if duration_sec is None else max(0.0, float(duration_sec))
        with self._lock:
            self._awake_until_mono = 0.0 if dur <= 0.0 else (now_m + dur)

    def mark_wake_only(self, now_mono: Optional[float] = None) -> None:
        """Open a brief one-shot listening window after 'Hey Dona' or Admin 'Wake Now'."""
        dur = max(self.conversation_window_sec, self.wake_only_window_sec)
        self.mark_active(now_mono=now_mono, duration_sec=dur)

    def sleep(self) -> None:
        with self._lock:
            self._awake_until_mono = 0.0

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.enabled = bool(enabled)
            if not self.enabled:
                self._awake_until_mono = 0.0

    def remaining_awake_sec(self, now_mono: Optional[float] = None) -> float:
        now_m = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            return max(0.0, self._awake_until_mono - now_m)

    def is_awake(self, now_mono: Optional[float] = None) -> bool:
        return self.remaining_awake_sec(now_mono) > 0.0

    def check(self, transcript: str, now_mono: Optional[float] = None) -> WakeDecision:
        text = transcript.strip()
        if not text:
            return WakeDecision(False, "", False, "no_wake_word")

        with self._lock:
            enabled = self.enabled
            now_m = time.monotonic() if now_mono is None else now_mono
            awake = now_m < self._awake_until_mono

        if not enabled:
            return WakeDecision(True, text, False, "disabled")

        if self._leading_re.match(text):
            cleaned = self._leading_re.sub("", text).strip()
            if not any(ch.isalnum() for ch in cleaned):
                return WakeDecision(True, "", True, "wake_word")
            return WakeDecision(True, cleaned, False, "wake_word")

        if self._trailing_re is not None and self._trailing_re.search(text):
            return WakeDecision(True, text, False, "wake_word")

        if awake:
            return WakeDecision(True, text, False, "followup_window")

        return WakeDecision(False, "", False, "no_wake_word")

    def status_dict(self, now_mono: Optional[float] = None) -> dict[str, Any]:
        now_m = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            rem = max(0.0, self._awake_until_mono - now_m)
            return {
                "enabled": self.enabled,
                "wake_words": list(self.wake_words),
                "awake": (not self.enabled) or rem > 0.0,
                "remaining_sec": round(rem, 1),
                "window_sec": self.conversation_window_sec,
            }
