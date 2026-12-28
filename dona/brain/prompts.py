"""Config-driven per-situation prompt assembly and contextual idiom selector for Dona."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from pathlib import Path
import random
from typing import TYPE_CHECKING, Any, Optional, Sequence

import yaml

from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.weather import WeatherSnapshot

if TYPE_CHECKING:
    from dona.brain.state import DonaStateMachine, ProactiveEvent
    from dona.config import DonaConfig

DEFAULT_IDIOMS_PATH = Path(__file__).resolve().parent / "idioms.yaml"
DEFAULT_SITUATIONS_PATH = Path(__file__).resolve().parent / "situations.yaml"

_WEATHER_KEYWORDS = (
    "weather",
    "forecast",
    "rain",
    "raining",
    "rainy",
    "snow",
    "snowing",
    "umbrella",
    "jacket",
    "coat",
    "sweater",
    "outside",
    "sunny",
    "windy",
    "storm",
    "thunder",
    "cold out",
    "hot out",
    "chilly out",
    "temperature outside",
)
_SCREEN_KEYWORDS = (
    "on my phone",
    "scrolling",
    "stay up",
    "staying up",
    "late night",
    "gaming",
    "screen",
    "tiktok",
    "youtube",
    "instagram",
)


MOOD_ORDER: tuple[str, ...] = ("calm", "worried", "anxious", "scolding")
_SOFTENING_SITUATIONS: frozenset[str] = frozenset(
    {"calming_down", "user_obeyed", "false_alarm", "alarm_stopped"}
)


def patience_tier(patience: int) -> str:
    """Bucket 0-100 patience level into 'high', 'medium', or 'low'."""
    if patience >= 70:
        return "high"
    if patience >= 35:
        return "medium"
    return "low"


def mood_for_patience(base_mood: str, patience: int, situation_key: str = "") -> str:
    """Escalate target mood tag based on Dona's remaining patience (0-100)."""
    clean = (base_mood or "calm").strip().lower()
    if clean not in MOOD_ORDER:
        clean = "calm"
    if situation_key in _SOFTENING_SITUATIONS:
        return clean

    p = max(0, min(100, int(patience)))
    if p >= 70:
        shift = 0
    elif p >= 35:
        shift = 1
    elif p > 15:
        shift = 2
    else:
        shift = 3
    idx = min(len(MOOD_ORDER) - 1, MOOD_ORDER.index(clean) + shift)
    return MOOD_ORDER[idx]


def classify_weather_idiom_category(weather: Optional[WeatherSnapshot]) -> Optional[str]:
    """Map current WeatherSnapshot conditions to a matching idioms.yaml category."""
    if weather is None:
        return None
    cond = weather.condition.lower()
    if (
        weather.precipitation_mm > 0.1
        or any(tok in cond for tok in ("rain", "drizzle", "shower", "storm", "thunder", "hail"))
    ):
        return "weather_rain_storm"
    if weather.temperature_c <= 10.0 or any(tok in cond for tok in ("snow", "icy", "freeze", "frost")):
        return "weather_cold"
    if weather.temperature_c >= 27.0 or (weather.temperature_c >= 23.0 and weather.humidity_pct >= 72.0):
        return "weather_hot_humid"
    if weather.wind_speed_kmh >= 28.0:
        return "weather_windy"
    if any(tok in cond for tok in ("fog", "overcast", "cloudy")):
        return "weather_gloomy_fog"
    return "weather_sunny_pleasant"


class IdiomSelector:
    """Anti-repeat randomized selector over categorized idioms loaded from YAML."""

    def __init__(self, idioms_path: Path | str | None = None) -> None:
        self.path = Path(idioms_path) if idioms_path else DEFAULT_IDIOMS_PATH
        self._categories: dict[str, list[str]] = {}
        self._bags: dict[str, list[str]] = {}
        self._last_by_cat: dict[str, str] = {}
        self._recent_global: deque[str] = deque(maxlen=8)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._categories = {}
            return
        raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            self._categories = {}
            return
        cleaned: dict[str, list[str]] = {}
        for cat, items in raw.items():
            if not isinstance(items, list):
                continue
            deduped: list[str] = []
            seen: set[str] = set()
            for entry in items:
                text = str(entry).strip()
                if text and text not in seen:
                    seen.add(text)
                    deduped.append(text)
            if deduped:
                cleaned[str(cat)] = deduped
        self._categories = cleaned
        self._bags.clear()
        self._last_by_cat.clear()
        self._recent_global.clear()

    def list_categories(self) -> dict[str, list[str]]:
        return {cat: list(items) for cat, items in self._categories.items()}

    def _draw_from_category(self, category: str, rng: random.Random) -> Optional[str]:
        pool = self._categories.get(category)
        if not pool:
            return None

        bag = self._bags.setdefault(category, [])
        if not bag:
            bag.extend(pool)
            rng.shuffle(bag)
            last_cat = self._last_by_cat.get(category)
            # Ensure bag-boundary reshuffle never repeats last drawn item immediately.
            if len(bag) > 1 and (bag[-1] == last_cat or bag[-1] in self._recent_global):
                for idx in range(len(bag) - 1):
                    if bag[idx] != last_cat and bag[idx] not in self._recent_global:
                        bag[-1], bag[idx] = bag[idx], bag[-1]
                        break

        last_global = self._recent_global[-1] if self._recent_global else None
        last_cat = self._last_by_cat.get(category)
        chosen: Optional[str] = None
        for idx in range(len(bag) - 1, -1, -1):
            candidate = bag[idx]
            if candidate != last_cat and candidate != last_global:
                chosen = bag.pop(idx)
                break
        if chosen is None:
            chosen = bag.pop()

        self._last_by_cat[category] = chosen
        self._recent_global.append(chosen)
        return chosen

    def pick(
        self,
        categories: Sequence[str],
        *,
        probability: float = 0.6,
        rng: Optional[random.Random] = None,
        force: bool = False,
    ) -> Optional[tuple[str, str]]:
        """Pick one contextual idiom from allowed categories without immediate repeats."""
        chooser = rng or random
        prob = max(0.0, min(1.0, float(probability)))
        if not force and chooser.random() > prob:
            return None

        valid_cats = [c for c in categories if self._categories.get(c)]
        if not valid_cats:
            return None
        chosen_cat = chooser.choice(valid_cats)
        idiom = self._draw_from_category(chosen_cat, chooser)
        if idiom is None:
            return None
        return chosen_cat, idiom


class PromptBuilder:
    """Assembles situation-focused directives with contextual idioms and anti-repetition."""

    def __init__(
        self,
        situations_path: Path | str | None = None,
        idioms_path: Path | str | None = None,
    ) -> None:
        self.situations_path = Path(situations_path) if situations_path else DEFAULT_SITUATIONS_PATH
        self.idioms = IdiomSelector(idioms_path=idioms_path)
        self._situations: dict[str, dict[str, Any]] = {}
        self._recent_replies: deque[str] = deque(maxlen=6)
        self._load_situations()

    def _load_situations(self) -> None:
        if not self.situations_path.exists():
            self._situations = {}
            return
        raw = yaml.safe_load(self.situations_path.read_text(encoding="utf-8")) or {}
        entries = raw.get("situations") if isinstance(raw, dict) else {}
        if not isinstance(entries, dict):
            self._situations = {}
            return
        self._situations = {str(k): dict(v) for k, v in entries.items() if isinstance(v, dict)}

    def list_situations(self) -> list[str]:
        return list(self._situations.keys())

    def record_spoken(self, reply: str) -> None:
        clean = " ".join(reply.strip().split())
        if clean:
            self._recent_replies.append(clean)

    def get_recent_replies(self) -> list[str]:
        return list(self._recent_replies)

    @staticmethod
    def resolve_proactive_situation(
        event: "ProactiveEvent",
        reading: Optional[SensorReading],
        config: "DonaConfig",
    ) -> str:
        """Map a ProactiveEvent.kind + sensor thresholds to a situations.yaml key."""
        kind = event.kind
        if kind == "smoke":
            return "smoke_spike"
        if kind == "air_quality":
            return "air_quality_poor"
        if kind == "temperature":
            if reading is not None and reading.temperature_c > config.temp_high_c:
                return "temperature_hot"
            return "temperature_cold"
        if kind == "humidity":
            if reading is not None and reading.humidity_pct < config.humidity_low:
                return "humidity_dry"
            return "humidity_damp"
        if kind == "hydration":
            return "hydration_reminder"
        if kind in ("punctuality", "empty_room", "sees_you", "ignored_no_eye_contact"):
            return kind
        return "general_chat"

    @staticmethod
    def resolve_user_situation(
        user_text: str,
        *,
        intent: Optional[str] = None,
        cleared: Sequence[str] = (),
        now: Optional[datetime] = None,
    ) -> str:
        """Map a conversational turn into its active situation template key."""
        if intent == "false_alarm":
            return "false_alarm"
        if intent == "furious_smoking":
            return "confirmed_smoking"
        if intent == "calming_down":
            return "calming_down"
        if cleared:
            return "user_obeyed"

        low = user_text.strip().lower()
        if intent == "disagreeing":
            if any(tok in low for tok in _SCREEN_KEYWORDS):
                return "late_night_screen"
            return "disagreeing_disapproving"

        if any(tok in low for tok in _WEATHER_KEYWORDS):
            return "weather_chat"

        ref = now or datetime.now()
        if (ref.hour >= 23 or ref.hour < 5) and any(tok in low for tok in _SCREEN_KEYWORDS):
            return "late_night_screen"

        return "general_chat"

    def _resolve_categories(
        self,
        raw_categories: Sequence[str],
        *,
        weather: Optional[WeatherSnapshot],
        hydration_enabled: bool,
        situation_key: str,
    ) -> list[str]:
        resolved: list[str] = []
        for cat in raw_categories:
            if cat == "weather_auto":
                mapped = classify_weather_idiom_category(weather)
                if mapped:
                    resolved.append(mapped)
            elif cat == "health_food_hydration" and not hydration_enabled and situation_key != "hydration_reminder":
                continue
            else:
                resolved.append(cat)
        return resolved

    @staticmethod
    def _resolve_escalation_note(
        situation_key: str,
        spec: dict[str, Any],
        context: dict[str, Any],
    ) -> Optional[str]:
        notes = spec.get("escalation_notes")
        if not isinstance(notes, dict):
            return None

        if situation_key == "morning_alarm":
            ring_count = int(context.get("ring_count", 1) or 1)
            snooze_count = int(context.get("snooze_count", 0) or 0)
            step = max(1, min(5, max(ring_count, snooze_count + 1)))
            return notes.get(f"step_{step}")

        if situation_key == "punctuality":
            mins_raw = context.get("minutes_left")
            if mins_raw is not None:
                mins_left = float(mins_raw)
                if mins_left <= 0.0:
                    return notes.get("overdue")
                if mins_left <= 3.0:
                    return notes.get("now")
                if mins_left <= 10.0:
                    return notes.get("soon")
                return notes.get("early")
        return None

    def build_situation_block(
        self,
        situation_key: str,
        *,
        state: "DonaStateMachine",
        reading: Optional[SensorReading] = None,
        iaq: Optional[IAQAssessment] = None,
        weather: Optional[WeatherSnapshot] = None,
        context: Optional[dict[str, Any]] = None,
        now: Optional[datetime] = None,
        include_idiom: bool = True,
        force_idiom: bool = False,
        target_mood: Optional[str] = None,
        rng: Optional[random.Random] = None,
    ) -> tuple[str, Optional[str]]:
        """Assemble an ACTIVE SITUATION DIRECTIVE block plus an optional contextual idiom."""
        spec = self._situations.get(situation_key) or self._situations.get("general_chat") or {}
        resolved_key = situation_key if situation_key in self._situations else "general_chat"
        tier = patience_tier(int(state.patience))

        if target_mood and target_mood.strip():
            default_mood = target_mood.strip().lower()
        else:
            spec_mood = str(spec.get("default_mood") or state.current_mood or "calm").strip().lower()
            shifted = mood_for_patience(spec_mood, int(state.patience), resolved_key)
            if (
                resolved_key in ("morning_alarm", "punctuality")
                and state.current_mood in MOOD_ORDER
                and shifted in MOOD_ORDER
            ):
                default_mood = MOOD_ORDER[
                    max(MOOD_ORDER.index(state.current_mood), MOOD_ORDER.index(shifted))
                ]
            else:
                default_mood = shifted
        objective = str(spec.get("objective") or "Respond naturally as Dona.")
        focus_rule = str(
            spec.get("focus_rule")
            or "Focus strictly on this active situation; never bring up unrelated obsessions."
        )
        tone_map = spec.get("tone_by_patience") if isinstance(spec.get("tone_by_patience"), dict) else {}
        tone_note = str(tone_map.get(tier) or tone_map.get("high") or "").strip()

        merged_ctx: dict[str, Any] = dict(context or {})
        esc_note = self._resolve_escalation_note(resolved_key, spec, merged_ctx)

        lines: list[str] = [
            f"ACTIVE SITUATION DIRECTIVE ({resolved_key}):",
            f"- Target mood tag to emit first: [MOOD:{default_mood}] (adjust only if user wording clearly shifts mood)",
            f"- Objective: {objective}",
            f"- Single-focus rule: {focus_rule}",
            f"- Patience calibration ({state.patience}/100, tier={tier}): {tone_note}" if tone_note else f"- Patience: {state.patience}/100 ({tier})",
        ]
        if esc_note:
            lines.append(f"- Escalation stage: {esc_note}")

        if merged_ctx:
            lines.append("- Verified situation facts:")
            for k, v in merged_ctx.items():
                if v is None or v == "":
                    continue
                pretty_k = str(k).replace("_", " ")
                lines.append(f"  * {pretty_k}: {v}")

        chosen_idiom: Optional[str] = None
        if include_idiom:
            raw_cats = [str(c) for c in (spec.get("idiom_categories") or [])]
            resolved_cats = self._resolve_categories(
                raw_cats,
                weather=weather,
                hydration_enabled=bool(state.config.hydration_enabled),
                situation_key=resolved_key,
            )
            prob = float(spec.get("idiom_probability", 0.5))
            picked = self.idioms.pick(resolved_cats, probability=prob, rng=rng, force=force_idiom)
            if picked is not None:
                chosen_cat, chosen_idiom = picked
                lines.append(
                    f"- Optional natural idiom inspiration ({chosen_cat}): \"{chosen_idiom}\" "
                    "(weave its idea/wording in casually ONLY if it flows naturally, or invent a fresh mom turn of phrase)."
                )

        if self._recent_replies:
            lines.append(
                "- AVOID REPEATING RECENT PHRASING "
                "(NEVER reuse the same opening 3-4 words or sentence structure as these recent lines):"
            )
            for recent in list(self._recent_replies)[-4:]:
                lines.append(f"  * \"{recent}\"")

        return "\n".join(lines), chosen_idiom
