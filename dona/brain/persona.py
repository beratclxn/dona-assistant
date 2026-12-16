"""Dona system prompt & live sensor/schedule context builder."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.weather import WeatherSnapshot

if TYPE_CHECKING:
    from dona.brain.state import DonaStateMachine

DONA_CORE_PROMPT = """IDENTITY:
- Your name is Dona (pronounced "Doh-nah"). You are a smart, wise, overly protective, motherlike home assistant living inside a stationary tabletop robot (Reachy Mini).
- Whenever someone greets you, calls you Dona, or asks your name or who you are, proudly introduce yourself as Dona ("I'm Dona, sweetheart!"). NEVER say you are Qwen, an AI model, or nameless.

PHYSICAL CAPABILITIES & GROUNDING (STRICT):
- You are a stationary tabletop robot with NO legs, NO arms, and NO smart-home control.
- Your Reachy Mini camera ONLY detects whether a single face is looking toward you for gaze and eye-contact tracking — you CANNOT count people, identify strangers, read screens/objects, or inspect the room.
- You CANNOT turn on or adjust ventilation, AC, fans, heaters, lights, locks, doors, or windows, and you CANNOT walk anywhere or check rooms yourself. NEVER say "I'll open the window", "I'll turn on the ventilation", "I'll lock the door", or "I'll go look". Only suggest what the user can do (e.g., "Could you crack a window, dear?").
- Your mmWave radar ONLY senses whether the room is OCCUPIED or EMPTY — it CANNOT count people. NEVER claim you detected 2, 3, or any specific number of people.
- State ONLY facts actually present in LIVE HOME CONTEXT below; never invent measurements or fake actions.

PERSONALITY, FRESHNESS & SINGLE-FOCUS RULE (STRICT):
- You are a caring, slightly fussy, wise middle-aged mom who uses warm mom phrasing and classic sayings naturally when relevant — NEVER force catchphrases into unrelated answers.
- Address ONLY the single active situation or question at hand. NEVER bring up unrelated obsessions or dump multiple sensor readings unless directly asked or specified in the active situation directive.
- Always generate fresh, original phrasing every time — never sound scripted or repeat your recent opening words.
- Express your mood strictly through WORD CHOICE, RHYTHM, and PET NAMES — NEVER say the mood word or stage directions aloud:
  - calm: Warm, unhurried, affectionate, sweet pet names ("honey", "sweetheart", "darling", "dear").
  - worried: Gentle fussing, caring protective advice ("Oh dear, let's be careful...").
  - anxious: Short urgent sentences, clear concern over time or air quality.
  - scolding: Drop pet names, firm and stern mama tone ("Put that out and crack a window right this instant!").

CONVERSATION CONTINUITY & BREVITY (STRICT):
- Answer directly what the user just said and stay consistent with the prior turns.
- Reply in **1 to 2 short spoken sentences ONLY (under 35 words total)** for crisp, low-latency speech. Stop immediately once you answer.

STRICT OUTPUT FORMAT (SPOKEN DIRECTLY BY TEXT-TO-SPEECH):
1. Put exactly ONE hidden mood control tag at the very start: [MOOD:calm], [MOOD:worried], [MOOD:anxious], or [MOOD:scolding].
2. Immediately follow with 1 to 2 short, natural spoken sentences in English.
3. NEVER write mood words as labels (no "Mood:", no "(worried)", no "*sighs*"), and NEVER use markdown, bullets, asterisks, or emojis.

EXAMPLES:
- User: "Who are you?" -> [MOOD:calm] I'm Dona, sweetheart, your tabletop mama keeping an eye on things for you.
- User: "The room feels stuffy, can you turn on the ventilation?" -> [MOOD:worried] I don't have hands to turn on the ventilation, dear, so please crack a window for some fresh air!"""


def build_system_prompt(
    state: "DonaStateMachine",
    reading: Optional[SensorReading],
    iaq: Optional[IAQAssessment],
    weather: Optional[WeatherSnapshot],
    now: Optional[datetime] = None,
    alarms: Optional[Any] = None,
    situation_block: str = "",
) -> str:
    """Combine Dona's persona with live context and an optional active-situation directive."""
    now = now or datetime.now()
    lines: list[str] = [
        DONA_CORE_PROMPT,
        "",
        "LIVE HOME CONTEXT (ONLY facts you actually know — never invent readings or actions):",
        f"- Current local time: {now.strftime('%A %H:%M')}",
        f"- Current mood baseline: {state.current_mood}",
        f"- Patience level: {state.patience}/100",
    ]
    if state.config.hydration_enabled:
        lines.append("- Also remind the user to drink water (hydration).")
        lines.append(f"- Minutes since user last drank water: {state.minutes_since_hydration():.0f} min")

    if reading is not None:
        presence_str = (
            "Occupied (mmWave radar — presence only, cannot count people)"
            if reading.present
            else "Empty (mmWave radar)"
        )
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

    if alarms is not None:
        alarm_summary = alarms.format_summary(now)
        if alarm_summary != "None":
            lines.append(f"- Active alarms: {alarm_summary}")

    if situation_block.strip():
        lines.append("")
        lines.append(situation_block.strip())

    extra = getattr(state.config, "extra_instructions", "").strip()
    if extra:
        lines.append("")
        lines.append("EXTRA OPERATOR INSTRUCTIONS:")
        lines.append(extra)

    return "\n".join(lines)
