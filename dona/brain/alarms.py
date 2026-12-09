"""Persistent alarms, countdown timers, synthesized chimes, and EN/TR voice parsing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Optional
import uuid

import numpy as np

logger = logging.getLogger(__name__)

_RING_MOODS: tuple[str, ...] = ("calm", "worried", "anxious", "scolding")

_RINGING_STOP_RE = re.compile(
    r"\b(?:stop|i'?m\s+up|im\s+up|awake|turn\s+off|shut\s+off|dismiss|quiet|silence|okay|ok|"
    r"kapat|sustur|durdur|uyand[ıi]m|kalkt[ıi]m|tamam)\b",
    re.IGNORECASE,
)
_RINGING_SNOOZE_RE = re.compile(
    r"\b(?:snooze|ertele)(?:\s+(?:for\s+)?(\d+)\s*(?:min|mins|minute|minutes|dakika|dk)?)?\b",
    re.IGNORECASE,
)
_TR_SNOOZE_PREFIX_RE = re.compile(
    r"\b(\d+)\s*(?:dakika|dk)\s*(?:sonra|ertele)\b",
    re.IGNORECASE,
)
_CANCEL_ALL_RE = re.compile(
    r"(?:cancel|clear|delete|remove)\s+(?:all\s+)?alarms?|"
    r"(?:t[üu]m\s+)?alarmlar[ıi]\s*(?:sil|iptal(?:\s+et)?|temizle)|"
    r"alarm[ıi]\s*(?:iptal(?:\s+et)?|sil)",
    re.IGNORECASE,
)
_EXPLICIT_STOP_RE = re.compile(
    r"(?:stop|turn\s+off|dismiss|silence)\s+(?:the\s+|my\s+)?(?:alarm|timer)|"
    r"(?:alarm[ıi]|zamanlay[ıi]c[ıi]y[ıi])\s*(?:kapat|durdur|sustur)",
    re.IGNORECASE,
)
_EN_REL_RE = re.compile(
    r"(?:(?:set|start|create|add)\s+(?:an?\s+)?)?(?:alarm|timer|reminder)\s+(?:for|in)\s+"
    r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
    re.IGNORECASE,
)
_EN_IN_FIRST_RE = re.compile(
    r"\bin\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b.*?\b(?:alarm|timer)\b",
    re.IGNORECASE,
)
_TR_REL_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(saniye|sn|dakika|dk|saat)(?:y[ea]|l[ıi]k|\s+sonra)?\s+"
    r"(?:bir\s+)?(?:alarm|zamanlay[ıi]c[ıi]|saya[çc]|timer)(?:\s*kur)?",
    re.IGNORECASE,
)
_EN_AT_RE = re.compile(
    r"(?:(?:set\s+(?:an?\s+)?alarm|wake\s+me(?:\s+up)?|alarm)\s+(?:for|at)|at)\s*"
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
    re.IGNORECASE,
)
_TR_AT_RE = re.compile(
    r"(?:(?:saat\s*)?(\d{1,2})(?:[:.](\d{2}))?(?:'?[ae]|a|e|da|de)?\s*"
    r"(?:sabah|ak[şs]am|gece|[öo][ğg]len)?\s*alarm(?:\s*kur)?|"
    r"alarm(?:\s*kur)?\s*(?:saat\s*)?(\d{1,2})[:.](\d{2}))",
    re.IGNORECASE,
)


def _unit_to_minutes(amount: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith(("sec", "san", "sn")):
        return max(0.05, amount / 60.0)
    if u.startswith(("hour", "hr", "saat")):
        return amount * 60.0
    return amount


def _normalize_clock(hour: int, minute: int, ampm: str | None, text_lower: str) -> tuple[int, int] | None:
    if minute < 0 or minute > 59 or hour < 0 or hour > 23:
        return None
    if ampm:
        ap = ampm.lower()
        if hour > 12:
            return None
        if ap == "pm" and hour < 12:
            hour += 12
        elif ap == "am" and hour == 12:
            hour = 0
    elif any(w in text_lower for w in ("akşam", "aksam", "gece")) and 1 <= hour <= 11:
        hour += 12
    return hour, minute


def _extract_label(text: str, default: str) -> str:
    m = re.search(r"(?:called|named|for|label)\s+['\"]?([a-zA-Z0-9 _-]{2,32})['\"]?$", text.strip(), re.IGNORECASE)
    if m:
        candidate = m.group(1).strip()
        if not re.match(r"^\d", candidate) and candidate.lower() not in ("tomorrow", "morning", "tonight"):
            return candidate
    return default


def parse_alarm_command(
    text: str,
    *,
    has_ringing: bool = False,
    now: Optional[datetime] = None,  # noqa: ARG001
) -> Optional[dict[str, Any]]:
    """Parse English or Turkish voice/chat commands for alarms & timers."""
    clean = text.strip()
    if not clean:
        return None
    low = clean.lower()

    if has_ringing:
        m_snooze_tr = _TR_SNOOZE_PREFIX_RE.search(clean)
        if m_snooze_tr:
            return {"action": "snooze", "minutes": max(1, min(60, int(m_snooze_tr.group(1))))}
        m_snooze = _RINGING_SNOOZE_RE.search(clean)
        if m_snooze:
            mins = int(m_snooze.group(1)) if m_snooze.group(1) else 5
            return {"action": "snooze", "minutes": max(1, min(60, mins))}
        if _RINGING_STOP_RE.search(clean):
            return {"action": "stop"}

    if _CANCEL_ALL_RE.search(clean):
        return {"action": "cancel_all"}
    if _EXPLICIT_STOP_RE.search(clean):
        return {"action": "stop"}

    has_alarm_word = any(w in low for w in ("alarm", "timer", "wake me", "zamanlayıcı", "zamanlayici", "sayaç", "sayac"))
    if not has_alarm_word:
        return None

    m_snooze = _RINGING_SNOOZE_RE.search(clean)
    if m_snooze:
        mins = int(m_snooze.group(1)) if m_snooze.group(1) else 5
        return {"action": "snooze", "minutes": max(1, min(60, mins))}

    for rel_re in (_EN_REL_RE, _EN_IN_FIRST_RE, _TR_REL_RE):
        m_rel = rel_re.search(clean)
        if m_rel:
            amount = float(m_rel.group(1))
            mins = _unit_to_minutes(amount, m_rel.group(2))
            if mins > 0:
                default_label = "Timer" if ("timer" in low or "zamanlay" in low) else "Alarm"
                return {"action": "set_in", "minutes": round(mins, 2), "label": _extract_label(clean, default_label)}

    m_en_at = _EN_AT_RE.search(clean)
    if m_en_at:
        h = int(m_en_at.group(1))
        m = int(m_en_at.group(2) or 0)
        norm = _normalize_clock(h, m, m_en_at.group(3), low)
        if norm is not None:
            return {"action": "set_at", "hour": norm[0], "minute": norm[1], "label": _extract_label(clean, "Alarm")}

    m_tr_at = _TR_AT_RE.search(clean)
    if m_tr_at:
        h_raw = m_tr_at.group(1) or m_tr_at.group(3)
        m_raw = m_tr_at.group(2) or m_tr_at.group(4) or "0"
        if h_raw is not None:
            norm = _normalize_clock(int(h_raw), int(m_raw), None, low)
            if norm is not None:
                return {"action": "set_at", "hour": norm[0], "minute": norm[1], "label": _extract_label(clean, "Alarm")}

    return None


def synthesize_alarm_chime(sample_rate: int = 24000, urgent: bool = False) -> tuple[np.ndarray, int]:
    """Generate a clean harmonic wake-up chime waveform without external files."""
    if urgent:
        notes = (1046.50, 1318.51, 1567.98, 1046.50, 1318.51, 1567.98)
        note_dur = 0.14
        gap_dur = 0.04
    else:
        notes = (523.25, 659.25, 783.99)
        note_dur = 0.28
        gap_dur = 0.06

    segments: list[np.ndarray] = []
    n_samples = int(sample_rate * note_dur)
    t = np.arange(n_samples, dtype=np.float32) / float(sample_rate)
    attack = max(1, int(0.015 * sample_rate))
    env = np.exp(-3.8 * t / note_dur)
    env[:attack] *= np.linspace(0.0, 1.0, attack, dtype=np.float32)
    gap = np.zeros(int(sample_rate * gap_dur), dtype=np.float32)

    for freq in notes:
        wave = (
            0.70 * np.sin(2.0 * np.pi * freq * t)
            + 0.22 * np.sin(2.0 * np.pi * (freq * 2.0) * t)
            + 0.08 * np.sin(2.0 * np.pi * (freq * 3.0) * t)
        ).astype(np.float32)
        segments.append(wave * env)
        segments.append(gap)

    audio = np.concatenate(segments) if segments else np.empty(0, dtype=np.float32)
    peak = float(np.max(np.abs(audio))) if len(audio) > 0 else 1.0
    if peak > 1e-6:
        audio = audio * (0.48 / peak)
    return audio.astype(np.float32), sample_rate


@dataclass
class AlarmItem:
    """Single alarm or timer entry."""

    id: str
    label: str
    trigger_at: datetime
    ringing: bool = False
    ring_count: int = 0
    last_rung_monotonic: float = 0.0
    dismissed: bool = False
    snooze_minutes: int = 5

    def to_dict(self, now: Optional[datetime] = None) -> dict[str, Any]:
        ref = now or datetime.now()
        due_in_min = round((self.trigger_at - ref).total_seconds() / 60.0, 1)
        return {
            "id": self.id,
            "label": self.label,
            "time_str": self.trigger_at.strftime("%H:%M"),
            "trigger_at": self.trigger_at.isoformat(timespec="seconds"),
            "due_in_min": due_in_min,
            "ringing": self.ringing,
            "ring_count": self.ring_count,
            "dismissed": self.dismissed,
            "snooze_minutes": self.snooze_minutes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AlarmItem":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            label=str(data.get("label") or "Alarm"),
            trigger_at=datetime.fromisoformat(str(data["trigger_at"])),
            ringing=bool(data.get("ringing", False)),
            ring_count=int(data.get("ring_count", 0)),
            last_rung_monotonic=0.0,  # Never persist monotonic clock across restarts
            dismissed=bool(data.get("dismissed", False)),
            snooze_minutes=int(data.get("snooze_minutes", 5)),
        )


def motherly_wakeup_line(alarm: AlarmItem) -> str:
    """Crisp, non-blocking escalated motherly wake-up messages by ring_count."""
    lvl = max(1, alarm.ring_count)
    label = alarm.label
    t_str = alarm.trigger_at.strftime("%H:%M")
    if lvl == 1:
        return f"Good morning sweetheart! Your {label} alarm for {t_str} is ringing. Time to wake up, darling!"
    if lvl == 2:
        return f"Honey, your {label} alarm is still ringing! Come on now, sit up and say stop when you are awake."
    if lvl == 3:
        return f"Sweetheart, please wake up right now! Your {label} alarm has gone off {lvl} times already."
    return f"Up and at them right this instant! Turn off your {label} alarm and get moving!"


class AlarmManager:
    """Thread-safe persistent alarm & timer manager."""

    def __init__(self, storage_path: Optional[Path] = None) -> None:
        self.storage_path = storage_path
        self._lock = threading.Lock()
        self._alarms: list[AlarmItem] = []
        self._load()

    def _load(self) -> None:
        if self.storage_path is None or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                loaded = [AlarmItem.from_dict(item) for item in raw if isinstance(item, dict)]
                self._alarms = [a for a in loaded if not a.dismissed]
        except Exception as exc:
            logger.warning("Failed loading alarms from %s: %s", self.storage_path, exc)

    def _save_locked(self) -> None:
        if self.storage_path is None:
            return
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            payload = [a.to_dict() for a in self._alarms if not a.dismissed]
            self.storage_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed saving alarms to %s: %s", self.storage_path, exc)

    @staticmethod
    def mood_for_ring_count(ring_count: int) -> str:
        idx = min(len(_RING_MOODS) - 1, max(0, ring_count - 1))
        return _RING_MOODS[idx]

    def add_alarm_at(
        self,
        hour: int,
        minute: int,
        label: str = "Alarm",
        now: Optional[datetime] = None,
    ) -> AlarmItem:
        ref = now or datetime.now()
        target = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= ref:
            target += timedelta(days=1)
        item = AlarmItem(id=uuid.uuid4().hex[:8], label=label.strip() or "Alarm", trigger_at=target)
        with self._lock:
            self._alarms.append(item)
            self._alarms.sort(key=lambda a: a.trigger_at)
            self._save_locked()
        return item

    def add_timer(
        self,
        minutes: float,
        label: str = "Timer",
        now: Optional[datetime] = None,
    ) -> AlarmItem:
        ref = now or datetime.now()
        target = ref + timedelta(minutes=max(0.05, float(minutes)))
        item = AlarmItem(id=uuid.uuid4().hex[:8], label=label.strip() or "Timer", trigger_at=target)
        with self._lock:
            self._alarms.append(item)
            self._alarms.sort(key=lambda a: a.trigger_at)
            self._save_locked()
        return item

    def remove_alarm(self, alarm_id: str) -> bool:
        with self._lock:
            before = len(self._alarms)
            self._alarms = [a for a in self._alarms if a.id != alarm_id]
            removed = len(self._alarms) < before
            if removed:
                self._save_locked()
            return removed

    def dismiss_alarm(self, alarm_id: Optional[str] = None) -> list[AlarmItem]:
        changed: list[AlarmItem] = []
        with self._lock:
            for item in self._alarms:
                if item.dismissed:
                    continue
                if alarm_id is not None and item.id != alarm_id:
                    continue
                if alarm_id is None and not item.ringing:
                    continue
                item.ringing = False
                item.dismissed = True
                changed.append(item)
            if changed:
                self._alarms = [a for a in self._alarms if not a.dismissed]
                self._save_locked()
        return changed

    def snooze_alarm(
        self,
        alarm_id: Optional[str] = None,
        minutes: int = 5,
        now: Optional[datetime] = None,
    ) -> list[AlarmItem]:
        ref = now or datetime.now()
        snooze_mins = max(1, min(60, int(minutes)))
        changed: list[AlarmItem] = []
        with self._lock:
            for item in self._alarms:
                if item.dismissed:
                    continue
                if alarm_id is not None and item.id != alarm_id:
                    continue
                if alarm_id is None and not item.ringing:
                    continue
                item.ringing = False
                item.ring_count = 0
                item.last_rung_monotonic = 0.0
                item.trigger_at = ref + timedelta(minutes=snooze_mins)
                item.snooze_minutes = snooze_mins
                changed.append(item)
            if changed:
                self._alarms.sort(key=lambda a: a.trigger_at)
                self._save_locked()
        return changed

    def cancel_all(self) -> int:
        with self._lock:
            count = len([a for a in self._alarms if not a.dismissed])
            self._alarms.clear()
            self._save_locked()
            return count

    def has_ringing(self) -> bool:
        with self._lock:
            return any(a.ringing and not a.dismissed for a in self._alarms)

    def get_ringing(self) -> list[AlarmItem]:
        with self._lock:
            return [a for a in self._alarms if a.ringing and not a.dismissed]

    def list_active(self, now: Optional[datetime] = None) -> list[dict[str, Any]]:
        ref = now or datetime.now()
        with self._lock:
            return [a.to_dict(ref) for a in self._alarms if not a.dismissed]

    def format_summary(self, now: Optional[datetime] = None) -> str:
        items = self.list_active(now)
        if not items:
            return "None"
        parts = []
        for item in items:
            state_tag = " [RINGING!]" if item["ringing"] else f" (in {item['due_in_min']}m)"
            parts.append(f"{item['label']} at {item['time_str']}{state_tag}")
        return "; ".join(parts)

    def poll_due(
        self,
        now_wall: Optional[datetime] = None,
        now_mono: Optional[float] = None,
        repeat_interval_sec: float = 18.0,
    ) -> Optional[AlarmItem]:
        wall = now_wall or datetime.now()
        mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            for item in sorted(self._alarms, key=lambda a: a.trigger_at):
                if item.dismissed or item.trigger_at > wall:
                    continue
                if not item.ringing:
                    item.ringing = True
                    item.ring_count = 1
                    item.last_rung_monotonic = mono
                    self._save_locked()
                    return AlarmItem(**item.__dict__)
                if (mono - item.last_rung_monotonic) >= repeat_interval_sec:
                    item.ring_count += 1
                    item.last_rung_monotonic = mono
                    self._save_locked()
                    return AlarmItem(**item.__dict__)
        return None
