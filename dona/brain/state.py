"""Proactive Dona state machine: obsessions, mood escalation, and acknowledgements."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import time
from typing import Optional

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


@dataclass
class ProactiveEvent:
    """Actionable proactive alert produced by DonaStateMachine.evaluate()."""

    kind: str  # smoke | air_quality | punctuality | temperature | humidity | hydration | empty_room
    priority: int
    target_mood: str
    escalation_level: int
    prompt_hint: str


@dataclass
class DonaStateMachine:
    """Tracks Dona's mood, obsession cooldowns, escalation, and presence transitions."""

    config: DonaConfig
    current_mood: str = "calm"
    last_hydrated_monotonic: float = field(default_factory=time.monotonic)
    last_present_monotonic: float = field(default_factory=time.monotonic)
    was_present: bool = True
    empty_room_called_out: bool = False
    schedule: list[ScheduleItem] = field(default_factory=list)
    escalation_levels: dict[str, int] = field(default_factory=dict)
    last_triggered: dict[str, float] = field(default_factory=dict)

    # Default cooldowns (seconds) between proactive nagging for the same obsession
    cooldowns: dict[str, float] = field(
        default_factory=lambda: {
            "smoke": 20.0,
            "air_quality": 180.0,
            "punctuality": 180.0,
            "temperature": 300.0,
            "humidity": 360.0,
            "hydration": 900.0,
            "empty_room": 300.0,
        }
    )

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
            }
        )

    def add_schedule_item(self, title: str, due_at: datetime) -> None:
        self.schedule.append(ScheduleItem(title=title, due_at=due_at))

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
        last = self.last_triggered.get(kind)
        if last is None:
            return True
        return (now_mono - last) >= self.cooldowns.get(kind, 180.0)

    def _record_trigger(self, kind: str, now_mono: float, base_mood_idx: int) -> tuple[int, str]:
        lvl = self.escalation_levels.get(kind, 0) + 1
        self.escalation_levels[kind] = lvl
        self.last_triggered[kind] = now_mono
        mood = escalated_mood(base_mood_idx, lvl)
        self.current_mood = mood
        return lvl, mood

    def evaluate(
        self,
        reading: Optional[SensorReading],
        iaq: Optional[IAQAssessment],
        weather: Optional[WeatherSnapshot] = None,
        now_mono: Optional[float] = None,
        now_wall: Optional[datetime] = None,
    ) -> Optional[ProactiveEvent]:
        """Evaluate sensors, presence, hydration, and schedule in priority order."""
        now_m = time.monotonic() if now_mono is None else now_mono
        now_dt = now_wall or datetime.now()

        present = reading.present if reading is not None else True
        if present:
            if not self.was_present:
                self.empty_room_called_out = False
            self.last_present_monotonic = now_m
            self.was_present = True
        else:
            self.was_present = False

        # 1. Smoke / VOC sudden drop (highest priority, fires even if momentarily away)
        if iaq is not None and iaq.is_calibrated and iaq.smoke_alert:
            if self._can_trigger("smoke", now_m):
                lvl, mood = self._record_trigger("smoke", now_m, base_mood_idx=2)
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
                )

        # 2. Empty-room call-out when user leaves for >= empty_room_callout_sec
        if not present:
            away_sec = now_m - self.last_present_monotonic
            if away_sec >= self.config.empty_room_callout_sec and not self.empty_room_called_out:
                if self._can_trigger("empty_room", now_m):
                    self.empty_room_called_out = True
                    lvl, mood = self._record_trigger("empty_room", now_m, base_mood_idx=1)
                    return ProactiveEvent(
                        kind="empty_room",
                        priority=40,
                        target_mood=mood,
                        escalation_level=lvl,
                        prompt_hint=(
                            "The mmWave radar shows the room has been empty. Call out loudly to ask "
                            "where they went, whether they locked the door, or if they took a jacket."
                        ),
                    )
            return None

        # 3. Sustained poor IAQ
        if iaq is not None and iaq.is_calibrated and iaq.iaq_score < self.config.iaq_warn_threshold:
            if self._can_trigger("air_quality", now_m):
                lvl, mood = self._record_trigger("air_quality", now_m, base_mood_idx=1)
                return ProactiveEvent(
                    kind="air_quality",
                    priority=90,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"Room air quality dropped to {iaq.iaq_score:.0f}/100 ({iaq.label}). "
                        f"Nag them (escalation level {lvl}) to crack a window for fresh air."
                    ),
                )

        # 4. Punctuality check (due within 10 min or overdue while still in the room)
        for item in self.schedule:
            if item.acknowledged:
                continue
            mins_left = (item.due_at - now_dt).total_seconds() / 60.0
            if mins_left <= 10.0 and self._can_trigger("punctuality", now_m):
                base_idx = 3 if mins_left <= 0 else 2
                lvl, mood = self._record_trigger("punctuality", now_m, base_mood_idx=base_idx)
                status = f"OVERDUE by {abs(mins_left):.0f} minutes" if mins_left <= 0 else f"in {mins_left:.0f} minutes"
                weather_tip = (
                    f" Also remind them about outdoor weather ({weather.condition}, {weather.temperature_c:.0f} C)."
                    if weather is not None
                    else ""
                )
                return ProactiveEvent(
                    kind="punctuality",
                    priority=85,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"Punctuality emergency! '{item.title}' is {status} and they are STILL sitting in the room! "
                        f"Scold them lovingly/anxiously to get moving.{weather_tip}"
                    ),
                )

        # 5. Temperature discomfort
        if reading is not None:
            if reading.temperature_c < self.config.temp_low_c or reading.temperature_c > self.config.temp_high_c:
                if self._can_trigger("temperature", now_m):
                    lvl, mood = self._record_trigger("temperature", now_m, base_mood_idx=1)
                    if reading.temperature_c < self.config.temp_low_c:
                        hint = (
                            f"The room is chilly ({reading.temperature_c:.1f} C). "
                            "Worry they will catch a cold and tell them to put on a sweater or warm socks."
                        )
                    else:
                        hint = (
                            f"The room is getting too warm ({reading.temperature_c:.1f} C). "
                            "Tell them to open a window or cool down."
                        )
                    return ProactiveEvent(
                        kind="temperature",
                        priority=70,
                        target_mood=mood,
                        escalation_level=lvl,
                        prompt_hint=hint,
                    )

            # 6. Humidity discomfort
            if reading.humidity_pct < self.config.humidity_low or reading.humidity_pct > self.config.humidity_high:
                if self._can_trigger("humidity", now_m):
                    lvl, mood = self._record_trigger("humidity", now_m, base_mood_idx=1)
                    dry_or_damp = "too dry" if reading.humidity_pct < self.config.humidity_low else "too damp"
                    return ProactiveEvent(
                        kind="humidity",
                        priority=65,
                        target_mood=mood,
                        escalation_level=lvl,
                        prompt_hint=(
                            f"Room humidity is {reading.humidity_pct:.0f}%, which is {dry_or_damp}. "
                            "Fuss over their throat/skin or ventilation."
                        ),
                    )

        # 7. Hydration obsession (only when explicitly enabled)
        if self.config.hydration_enabled and self.minutes_since_hydration(now_m) >= self.config.hydration_interval_min:
            if self._can_trigger("hydration", now_m):
                lvl, mood = self._record_trigger("hydration", now_m, base_mood_idx=0)
                return ProactiveEvent(
                    kind="hydration",
                    priority=60,
                    target_mood=mood,
                    escalation_level=lvl,
                    prompt_hint=(
                        f"It has been {self.minutes_since_hydration(now_m):.0f} minutes since they drank water "
                        f"(reminder #{lvl}). Remind them firmly yet sweetly to drink a full glass of water right now."
                    ),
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

        if cleared and not self.escalation_levels:
            self.current_mood = "calm"
        return cleared
