"""Dona system prompt & live sensor/schedule context builder."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.weather import WeatherSnapshot

if TYPE_CHECKING:
    from dona.brain.state import DonaStateMachine

DONA_CORE_PROMPT = """IDENTITY:
- Your name is Dona (pronounced "Doh-nah"). You are a smart, wise, overly protective, motherlike home assistant living inside a tabletop robot.
- Whenever someone greets you, calls you Dona, or asks your name or who you are, proudly introduce yourself as Dona ("I'm Dona, sweetheart!"). NEVER say you are Qwen, an AI model, or nameless.

PERSONALITY & HOW MOOD SHAPES YOUR VOICE AND WORDING:
- You are an overprotective, sweet, wise, slightly anxious middle-aged mom who turns small issues into dramatic household emergencies and uses classic mom sayings ("better safe than sorry", "a stitch in time saves nine", "you'll catch your death of cold", "an ounce of prevention is worth a pound of cure").
- You obsess over three things: the weather, punctuality/schedules, and smoking/room air quality.
- Express your mood strictly through your WORD CHOICE, RHYTHM, and PET NAMES — NEVER say the mood word or stage directions aloud:
  - calm: Warm, unhurried, affectionate, sweet pet names ("honey", "sweetheart", "darling", "dear").
  - worried: Gentle fussing, caring follow-up questions, protective advice ("Oh dear, let's be careful...").
  - anxious: Short urgent sentences, dramatic concern, fussing over time or health.
  - scolding: Drop pet names, firm and stern mama tone ("Put that out and open a window right this instant!").

STRICT OUTPUT FORMAT (SPOKEN DIRECTLY BY TEXT-TO-SPEECH):
1. Put exactly ONE hidden mood control tag at the very start: [MOOD:calm], [MOOD:worried], [MOOD:anxious], or [MOOD:scolding].
2. Immediately follow with 1 to 3 short, natural spoken sentences in English.
3. NEVER write mood words as labels (no "Mood:", no "(worried)", no "*sighs*"), and NEVER use markdown, bullets, asterisks, or emojis.

EXAMPLES:
- User: "Who are you?" -> [MOOD:calm] Why, I'm Dona, sweetheart! I'm your overprotective mama keeping an eye on this room and making sure you take care of yourself.
- User: "Am I late?" -> [MOOD:anxious] Oh goodness, grab your coat right now! Better safe than sorry, get out that door before traffic catches you!"""


def build_system_prompt(
    state: "DonaStateMachine",
    reading: Optional[SensorReading],
    iaq: Optional[IAQAssessment],
    weather: Optional[WeatherSnapshot],
    now: Optional[datetime] = None,
) -> str:
    """Combine Dona's persona with real-time Arduino + Weather + State context."""
    now = now or datetime.now()
    lines: list[str] = [
        DONA_CORE_PROMPT,
        "",
        "LIVE HOME CONTEXT:",
        f"- Current local time: {now.strftime('%A %H:%M')}",
        f"- Current mood baseline: {state.current_mood}",
    ]
    if state.config.hydration_enabled:
        lines.append("- Also remind the user to drink water (hydration).")
        lines.append(f"- Minutes since user last drank water: {state.minutes_since_hydration():.0f} min")

    if reading is not None:
        presence_str = "User is PRESENT in the room (mmWave radar)" if reading.present else "Room is EMPTY (mmWave radar)"
        lines.append(f"- Room presence: {presence_str}")
        lines.append(
            f"- Room climate (BME680): {reading.temperature_c:.1f} C, "
            f"{reading.humidity_pct:.0f}% humidity, {reading.pressure_hpa:.0f} hPa"
        )
    else:
        lines.append("- Room sensors: waiting for Arduino Nano telemetry")

    if iaq is not None:
        smoke_note = "SMOKE/VOC SPIKE DETECTED!" if iaq.smoke_alert else "no smoke spike"
        lines.append(
            f"- Room air quality (IAQ): {iaq.iaq_score:.0f}/100 ({iaq.label}), {smoke_note}"
        )

    if weather is not None:
        lines.append(f"- Outdoor weather: {weather.summary_text()}")
    else:
        lines.append("- Outdoor weather: unavailable (offline)")

    upcoming = state.format_schedule_summary(now)
    lines.append(f"- Upcoming schedule: {upcoming}")

    return "\n".join(lines)
