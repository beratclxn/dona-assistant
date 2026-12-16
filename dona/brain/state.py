"""Proactive Dona state machine: obsessions, mood escalation, and acknowledgements."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Any, Optional

from dona.config import DonaConfig
from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.weather import WeatherSnapshot

MOOD_ORDER = ("calm", "worried", "anxious", "scolding")


def escalated_mood(base_index: int, level: int) -> str:
    idx = min(len(MOOD_ORDER) - 1, max(0, base_index + max(0, level - 1)))
    return MOOD_ORDER[idx]


@dataclass
class ScheduleItem:
    """User schedule item tracked by Dona for punctuality reminders."""

    title: str
    due_at: datetime
    acknowledged: bool = False
    source: str = "manual"
    uid: Optional[str] = None


@dataclass
class ProactiveEvent:
    """Actionable proactive alert produced by DonaStateMachine.evaluate()."""

    kind: str  # smoke | air_quality | punctuality | temperature | humidity | hydration | empty_room | sees_you
    priority: int
    target_mood: str
    escalation_level: int
    prompt_hint: str
    minutes_left: Optional[float] = None
    expression_category: Optional[str] = None
    expression_event_type: Optional[str] = None
    context: dict[str, Any] = field(default_factory=dict)
    silent_only: bool = False


@dataclass
class DonaStateMachine:
    """Tracks Dona's mood, obsession cooldowns, escalation, and presence transitions."""

    config: DonaConfig
    current_mood: str = "calm"
    patience: int = 100
    last_hydrated_monotonic: float = field(default_factory=time.monotonic)
    last_present_monotonic: float = field(default_factory=time.monotonic)
    last_away_monotonic: Optional[float] = None
    was_present: bool = True
    _presence_initialized: bool = False
    empty_room_called_out: bool = False
    _last_temp_sample: Optional[float] = None
    _last_humidity_sample: Optional[float] = None
    _last_sudden_change_mono: Optional[float] = None
    schedule: list[ScheduleItem] = field(default_factory=list)
    escalation_levels: dict[str, int] = field(default_factory=dict)
    last_triggered: dict[str, float] = field(default_factory=dict)
    last_any_alert_monotonic: Optional[float] = None
    condition_since: dict[str, float] = field(default_factory=dict)
    proactive_muted: bool = False

    # Default cooldowns (seconds) between proactive nagging for the same obsession
    cooldowns: dict[str, float] = field(
        default_factory=lambda: {
            "smoke": 60.0,
            "air_quality": 900.0,
            "punctuality": 300.0,
            "temperature": 1800.0,
            "humidity": 1800.0,
            "hydration": 900.0,
            "empty_room": 900.0,
            "sees_you": 7200.0,
            "ignored_no_eye_contact": 600.0,
        }
    )

    def __post_init__(self) -> None:
        self.cooldowns["sees_you"] = float(self.config.sees_you_cooldown_sec)

    def adjust_patience(self, delta: int) -> int:
        """Adjust Dona's 0-100 patience level cleanly within bounds."""
        self.patience = max(0, min(100, int(self.patience) + int(delta)))
        return self.patience

    def note_user_attention(self) -> None:
        """Reset silent-sulk escalation when the user looks at or interacts with Dona."""
        self.escalation_levels.pop("ignored_no_eye_contact", None)

    def apply_demo_fast_cooldowns(self) -> None:
        """Shorten proactive cooldowns for live demos."""
        self.cooldowns.update(
            {
                "smoke": 12.0,
                "air_quality": 30.0,
                "punctuality": 30.0,
                "temperature": 45.0,
                "humidity": 45.0,
                "hydration": 45.0,
                "empty_room": 20.0,
                "sees_you": 25.0,
                "ignored_no_eye_contact": 45.0,
            }
        )

    def add_schedule_item(
        self,
        title: str,
        due_at: datetime,
        *,
        source: str = "manual",
        uid: Optional[str] = None,
    ) -> None:
        self.schedule.append(ScheduleItem(title=title, due_at=due_at, source=source, uid=uid))

    def minutes_since_hydration(self, now_mono: Optional[float] = None) -> float:
        ref = time.monotonic() if now_mono is None else now_mono
        return max(0.0, (ref - self.last_hydrated_monotonic) / 60.0)

    def format_schedule_summary(self, now: Optional[datetime] = None) -> str:
        now = now or datetime.now()
        active = [item for item in self.schedule if not item.acknowledged]
        if not active:
            return "No urgent appointments recorded."
        parts = []
        for item in active:
            delta_min = (item.due_at - now).total_seconds() / 60.0
            if delta_min < 0:
                parts.append(f"{item.title} (OVERDUE by {abs(delta_min):.0f} min!)")
            else:
                parts.append(f"{item.title} (in {delta_min:.0f} min)")
        return "; ".join(parts)

    def _can_trigger(self, kind: str, now_mono: float) -> bool:
        if (
            kind != "smoke"
            and self.last_any_alert_monotonic is not None
            and (now_mono - self.last_any_alert_monotonic) < self.config.global_alert_cooldown_sec
        ):
            return False
        last = self.last_triggered.get(kind)
        if last is None:
            return True
        return (now_mono - last) >= self.cooldowns.get(kind, 900.0)

    def _record_trigger(self, kind: str, now_mono: float, base_mood_idx: int) -> tuple[int, str]:
        lvl = self.escalation_levels.get(kind, 0) + 1
        self.escalation_levels[kind] = lvl
        self.last_triggered[kind] = now_mono
        self.last_any_alert_monotonic = now_mono
        mood = escalated_mood(base_mood_idx, lvl)
        self.current_mood = mood
        return lvl, mood

    def _is_sustained(self, kind: str, active: bool, now_mono: float, required_sec: float) -> bool:
        """Require abnormal ambient readings to persist before raising a proactive alert."""
        if not active:
            self.condition_since.pop(kind, None)
            return False
        if required_sec <= 0.0:
            return True
        since = self.condition_since.setdefault(kind, now_mono)
        return (now_mono - since) >= required_sec

    def reset_cooldowns(self) -> None:
        """Clear all alert cooldowns, escalation counts, and condition timers."""
        self.last_triggered.clear()
        self.last_any_alert_monotonic = None
        self.condition_since.clear()
        self.escalation_levels.clear()
        self.current_mood = "calm"
        self.patience = 100

    def detect_sudden_sensor_change(
        self,
        reading: Optional[SensorReading],
        now_mono: Optional[float] = None,
    ) -> Optional[str]:
        """Detect sudden ambient spikes/drops for immediate surprised body expressions."""
        if reading is None:
            return None
        now_m = time.monotonic() if now_mono is None else now_mono
        prev_t = self._last_temp_sample
        prev_h = self._last_humidity_sample
        self._last_temp_sample = float(reading.temperature_c)
        self._last_humidity_sample = float(reading.humidity_pct)

        if prev_t is None or prev_h is None:
            return None
        if self._last_sudden_change_mono is not None and (now_m - self._last_sudden_change_mono) < 30.0:
            return None

        temp_delta = abs(float(reading.temperature_c) - prev_t)
        hum_delta = abs(float(reading.humidity_pct) - prev_h)
        if temp_delta >= 3.0 or hum_delta >= 15.0:
            self._last_sudden_change_mono = now_m
            return "surprised"
        return None

    def get_debug_timers(self, now_mono: Optional[float] = None) -> dict[str, Any]:
        """Expose live cooldowns and sustained-condition timers for the Admin X-Ray."""
        now_m = time.monotonic() if now_mono is None else now_mono
        global_rem = 0.0
        if self.last_any_alert_monotonic is not None:
            global_rem = max(0.0, self.config.global_alert_cooldown_sec - (now_m - self.last_any_alert_monotonic))

        categories: dict[str, dict[str, Any]] = {}
        for kind in ("smoke", "air_quality", "temperature", "humidity", "empty_room", "punctuality"):
            cd_sec = float(self.cooldowns.get(kind, 900.0))
            last = self.last_triggered.get(kind)
            cd_rem = max(0.0, cd_sec - (now_m - last)) if last is not None else 0.0
            since = self.condition_since.get(kind)
            sustained_sec = max(0.0, now_m - since) if since is not None else 0.0
            persist_req = (
                float(self.config.alert_persist_sec)
                if kind in ("air_quality", "temperature", "humidity")
                else 0.0
            )
            categories[kind] = {
                "cooldown_sec": round(cd_sec, 1),
                "cooldown_remaining_sec": round(cd_rem, 1),
                "sustained_sec": round(sustained_sec, 1),
                "persist_required_sec": round(persist_req, 1),
                "escalation_level": int(self.escalation_levels.get(kind, 0)),
            }
        return {
            "proactive_muted": self.proactive_muted,
            "global_cooldown_sec": round(float(self.config.global_alert_cooldown_sec), 1),
            "global_cooldown_remaining_sec": round(global_rem, 1),
            "categories": categories,
        }

    def evaluate(
        self,
        reading: Optional[SensorReading],
        iaq: Optional[IAQAssessment],
        weather: Optional[WeatherSnapshot] = None,
        now_mono: Optional[float] = None,
        now_wall: Optional[datetime] = None,
        *,
        face_just_appeared: bool = False,
        seconds_since_face: Optional[float] = None,
    ) -> Optional[ProactiveEvent]:
        """Evaluate sensors, presence, hydration, and schedule in priority order."""
        now_m = time.monotonic() if now_mono is None else now_mono
        now_dt = now_wall or datetime.now()

        present = reading.present if reading is not None else True
        returned_after_away = False
        if reading is not None:
            if not self._presence_initialized:
                self._presence_initialized = True
            elif present and not self.was_present:
                away_dur = (now_m - self.last_away_monotonic) if self.last_away_monotonic is not None else 0.0
                if away_dur >= 10.0:
                    returned_after_away = True

        if present:
            if not self.was_present:
                self.empty_room_called_out = False
            self.last_present_monotonic = now_m
            self.was_present = True
            self.last_away_monotonic = None
            if face_just_appeared or (seconds_since_face is not None and seconds_since_face < 5.0):
                self.note_user_attention()
        else:
            if self.was_present or self.last_away_monotonic is None:
                self.last_away_monotonic = now_m
            self.was_present = False

        # 1. Smoke / VOC sudden drop (highest priority, fires even if momentarily away)
        if iaq is not None and iaq.is_calibrated and iaq.smoke_alert:
            if self._can_trigger("smoke", now_m):
                lvl, mood = self._record_trigger("smoke", now_m, base_mood_idx=2)
                self.adjust_patience(-20)
                return ProactiveEvent(
                    kind="smoke",
                    priority=100,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        "URGENT: The BME680 gas sensor just detected a sudden smoke or VOC spike! "
                        "React like an overprotective mom catching someone smoking or leaving something burning. "
                        "Demand they open a window immediately."
                    ),
                    expression_category="sudden_change",
                    expression_event_type="fear",
                    context={
                        "iaq_score": round(iaq.iaq_score, 1),
                        "iaq_label": iaq.label,
                        "escalation_level": lvl,
                    },
                )

        # 2. Empty-room call-out when user leaves for >= empty_room_callout_sec
        if not present:
            away_sec = now_m - self.last_present_monotonic
            if away_sec >= self.config.empty_room_callout_sec and not self.empty_room_called_out:
                if self._can_trigger("empty_room", now_m):
                    self.empty_room_called_out = True
                    lvl, mood = self._record_trigger("empty_room", now_m, base_mood_idx=1)
                    self.adjust_patience(-10)
                    return ProactiveEvent(
                        kind="empty_room",
                        priority=40,
                        target_mood=mood,
                        escalation_level=lvl,
                        prompt_hint=(
                            "The mmWave radar shows the room has been empty. Call out loudly to ask "
                            "where they went, whether they locked the door, or if they took a jacket."
                        ),
                        expression_category="sad_ignored",
                        context={
                            "away_seconds": round(away_sec),
                            "escalation_level": lvl,
                        },
                    )
            return None

        # Track sustained abnormal ambient conditions cleanly across ticks
        persist_sec = self.config.alert_persist_sec
        iaq_poor = bool(
            iaq is not None and iaq.is_calibrated and iaq.iaq_score < self.config.iaq_warn_threshold
        )
        temp_bad = bool(
            reading is not None
            and (reading.temperature_c < self.config.temp_low_c or reading.temperature_c > self.config.temp_high_c)
        )
        hum_bad = bool(
            reading is not None
            and (reading.humidity_pct < self.config.humidity_low or reading.humidity_pct > self.config.humidity_high)
        )
        iaq_sustained = self._is_sustained("air_quality", iaq_poor, now_m, persist_sec)
        temp_sustained = self._is_sustained("temperature", temp_bad, now_m, persist_sec)
        hum_sustained = self._is_sustained("humidity", hum_bad, now_m, persist_sec)

        if self.proactive_muted:
            return None

        # 3. Sustained poor IAQ
        if iaq_sustained and iaq is not None:
            if self._can_trigger("air_quality", now_m):
                lvl, mood = self._record_trigger("air_quality", now_m, base_mood_idx=1)
                self.adjust_patience(-8)
                return ProactiveEvent(
                    kind="air_quality",
                    priority=90,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"Room air quality has stayed low at {iaq.iaq_score:.0f}/100 ({iaq.label}). "
                        f"Gently suggest opening a window for fresh air (you cannot open it yourself)."
                    ),
                    expression_category="suspicious",
                    context={
                        "iaq_score": round(iaq.iaq_score, 1),
                        "iaq_label": iaq.label,
                        "escalation_level": lvl,
                    },
                )

        # 4. Punctuality check (due within 15 min or overdue while still in the room)
        for item in self.schedule:
            if item.acknowledged:
                continue
            mins_left = (item.due_at - now_dt).total_seconds() / 60.0
            if mins_left <= 15.0 and self._can_trigger("punctuality", now_m):
                base_idx = 3 if mins_left <= 0 else 2
                lvl, mood = self._record_trigger("punctuality", now_m, base_mood_idx=base_idx)
                self.adjust_patience(-12 if mins_left <= 0 else -5)
                status = f"OVERDUE by {abs(mins_left):.0f} minutes" if mins_left <= 0 else f"in {mins_left:.0f} minutes"
                weather_tip = (
                    f" Also mention outdoor weather ({weather.condition}, {weather.temperature_c:.0f} C)."
                    if weather is not None
                    else ""
                )
                return ProactiveEvent(
                    kind="punctuality",
                    priority=85,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"Punctuality reminder: '{item.title}' is {status}. "
                        f"Warn them briefly to head out.{weather_tip}"
                    ),
                    minutes_left=mins_left,
                    expression_category="being_late",
                    context={
                        "appointment_title": item.title,
                        "due_time": item.due_at.strftime("%H:%M"),
                        "minutes_left": round(mins_left, 1),
                        "status_text": status,
                        "outdoor_weather": weather.summary_text() if weather is not None else None,
                    },
                )

        # 5. Sustained temperature discomfort (extreme threshold)
        if temp_sustained and reading is not None:
            if self._can_trigger("temperature", now_m):
                lvl, mood = self._record_trigger("temperature", now_m, base_mood_idx=1)
                self.adjust_patience(-6)
                if reading.temperature_c < self.config.temp_low_c:
                    hint = (
                        f"The room has been cold ({reading.temperature_c:.1f} C) for a while. "
                        "Suggest putting on a sweater or turning on heating."
                    )
                    temp_direction = "too_cold"
                else:
                    hint = (
                        f"The room has been very hot ({reading.temperature_c:.1f} C) for a while. "
                        "Suggest opening a window or cooling the room down."
                    )
                    temp_direction = "too_hot"
                return ProactiveEvent(
                    kind="temperature",
                    priority=70,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=hint,
                    expression_category="sudden_change",
                    expression_event_type="surprised",
                    context={
                        "room_temperature_c": round(reading.temperature_c, 1),
                        "condition": temp_direction,
                        "escalation_level": lvl,
                    },
                )

        # 6. Sustained humidity discomfort
        if hum_sustained and reading is not None:
            if self._can_trigger("humidity", now_m):
                lvl, mood = self._record_trigger("humidity", now_m, base_mood_idx=1)
                self.adjust_patience(-5)
                dry_or_damp = "too dry" if reading.humidity_pct < self.config.humidity_low else "too damp"
                return ProactiveEvent(
                    kind="humidity",
                    priority=65,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"Room humidity has stayed at {reading.humidity_pct:.0f}% ({dry_or_damp}). "
                        "Mention it briefly and suggest ventilating or adjusting moisture."
                    ),
                    expression_category="sudden_change",
                    expression_event_type="surprised",
                    context={
                        "room_humidity_pct": round(reading.humidity_pct),
                        "condition": dry_or_damp,
                        "escalation_level": lvl,
                    },
                )

        # 7. Hydration obsession (only when explicitly enabled)
        if self.config.hydration_enabled and self.minutes_since_hydration(now_m) >= self.config.hydration_interval_min:
            if self._can_trigger("hydration", now_m):
                lvl, mood = self._record_trigger("hydration", now_m, base_mood_idx=0)
                self.adjust_patience(-5)
                mins_since = self.minutes_since_hydration(now_m)
                return ProactiveEvent(
                    kind="hydration",
                    priority=60,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"It has been {mins_since:.0f} minutes since they drank water "
                        f"(reminder #{lvl}). Remind them firmly yet sweetly to drink a full glass of water right now."
                    ),
                    context={
                        "minutes_since_water": round(mins_since),
                        "reminder_count": lvl,
                    },
                )

        # 8. User walks back into the room (first arrival or return after absence; 2-hour cooldown)
        never_greeted = self.last_triggered.get("sees_you") is None
        should_greet = returned_after_away or (never_greeted and face_just_appeared)
        if should_greet and self._can_trigger("sees_you", now_m):
            lvl, mood = self._record_trigger("sees_you", now_m, base_mood_idx=0)
            self.adjust_patience(5)
            return ProactiveEvent(
                kind="sees_you",
                priority=35,
                target_mood=mood,
                escalation_level=lvl,
                prompt_hint=(
                    "The user just walked into the room after being away. "
                    "Greet them briefly and affectionately with fresh wording like a warm, caring mom."
                ),
                expression_category="sees_you",
                context={
                    "trigger_source": "camera_face" if face_just_appeared else "radar_return",
                    "escalation_level": lvl,
                },
            )

        # 9. Present in room via radar, yet avoiding eye contact / ignoring Dona for long
        if (
            present
            and seconds_since_face is not None
            and seconds_since_face >= self.config.face_ignored_sec
            and self._can_trigger("ignored_no_eye_contact", now_m)
        ):
            lvl, mood = self._record_trigger("ignored_no_eye_contact", now_m, base_mood_idx=1)
            self.adjust_patience(-8)
            is_silent = lvl == 1
            return ProactiveEvent(
                kind="ignored_no_eye_contact",
                priority=30,
                target_mood=mood,
                escalation_level=lvl,
                prompt_hint=(
                    "You can tell they are in the room, yet they haven't looked at you or talked to you in ages. "
                    "Sound playfully hurt and lonely like an old-fashioned mom ('Nobody talks to their mother anymore...')."
                ),
                expression_category="sad_ignored",
                silent_only=is_silent,
                context={
                    "seconds_without_eye_contact": round(seconds_since_face),
                    "escalation_level": lvl,
                    "sulk_mode": "silent_body_only" if is_silent else "verbal_guilt_trip",
                },
            )

        return None

    def process_user_acknowledgement(self, user_text: str, now_mono: Optional[float] = None) -> list[str]:
        """Reset obsession escalations when user naturally confirms taking action."""
        now_m = time.monotonic() if now_mono is None else now_mono
        text = user_text.lower()
        cleared: list[str] = []

        if self.config.hydration_enabled and any(k in text for k in ("drank", "water", "hydrat", "sip", "glass")):
            self.last_hydrated_monotonic = now_m
            self.escalation_levels.pop("hydration", None)
            cleared.append("hydration")

        if any(k in text for k in ("opened window", "opened the window", "fresh air", "stopped smoking", "vent", "fan")):
            self.escalation_levels.pop("smoke", None)
            self.escalation_levels.pop("air_quality", None)
            cleared.append("air_quality")

        if any(k in text for k in ("leaving", "on my way", "going now", "heading out", "got it", "done")):
            for item in self.schedule:
                item.acknowledged = True
            self.escalation_levels.pop("punctuality", None)
            cleared.append("punctuality")

        if any(k in text for k in ("sweater", "socks", "heater", "ac ", "air conditioner", "warm")):
            self.escalation_levels.pop("temperature", None)
            cleared.append("temperature")

        if cleared:
            self.adjust_patience(12)
            if not self.escalation_levels:
                self.current_mood = "calm"
        return cleared

    def classify_user_intent(self, user_text: str) -> Optional[str]:
        """Classify user utterance cues into expression intent labels without LLM latency."""
        text = user_text.strip().lower()
        if not text:
            return None

        smoke_recent = "smoke" in self.escalation_levels or "air_quality" in self.escalation_levels
        if any(k in text for k in ("perfume", "deodorant", "cologne", "just steam", "cooking", "false alarm", "not smoke")):
            if smoke_recent:
                self.escalation_levels.pop("smoke", None)
                self.escalation_levels.pop("air_quality", None)
                self.current_mood = "calm"
                self.adjust_patience(10)
                return "false_alarm"

        if any(k in text for k in ("cigarette", "smoking", "vaping", "vape", "lit a", "light up")):
            self.adjust_patience(-25)
            return "furious_smoking"

        if any(k in text for k in ("calm down", "relax", "deep breath", "chill", "overreacting")):
            self.adjust_patience(15)
            self.current_mood = "calm"
            return "calming_down"

        if any(
            k in text
            for k in (
                "skip lunch",
                "skip dinner",
                "skip breakfast",
                "not eating",
                "won't eat",
                "stay up",
                "on my phone",
                "late night",
            )
        ):
            self.adjust_patience(-8)
            return "disagreeing"

        return None

    @staticmethod
    def classify_reply_expression(reply_text: str, user_text: str = "") -> Optional[str]:
        """Select a fitting conversational expression category from Dona's reply or context."""
        rep = reply_text.lower()
        usr = user_text.lower()

        if any(k in rep for k in ("cats and dogs", "haha", "back in my day", "old saying", "stitch in time", "no use crying")):
            return "funny_idiom"
        if any(k in rep for k in ("put that", "instant", "don't you dare", "screen time", "too late")):
            return "disapproving"
        if any(k in rep for k in ("oh no, no", "you're eating", "won't let you", "bundle up", "put on a")):
            return "disagreeing"
        if any(k in rep for k in ("good kiddo", "proud of you", "that's my", "good job", "well done")):
            return "obeyed"
        if any(k in rep for k in ("how was i supposed to know", "my bad", "oops", "i suppose i")):
            return "embarrassed"
        if any(k in usr for k in ("haha", "joke", "funny")):
            return "funny_idiom"
        return None
