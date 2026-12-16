"""Demo script aligned with Dona's production expression, prompt, and filler pipeline.

By default, plays (or dry-runs) all 15 Reachy Mini expression categories + idle breathing
while resolving the real `PromptBuilder` (`situations.yaml` + `idioms.yaml`) or `FILLER_SCRIPTS`
metadata for each step. Pass `--live-llm` and/or `--speak` to generate real LLM responses
and play audio through Reachy Mini / desktop audio.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import random
import sys
import time
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.audio.fillers import FILLER_SCRIPTS
from dona.audio.tts import TTSEngine, build_tts_engine
from dona.brain.llm import LLMBackend, build_llm_backend, parse_mood_and_stream_sentences
from dona.brain.persona import build_system_prompt
from dona.brain.prompts import PromptBuilder
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.robot.controller import DesktopFallbackRobot, ReachyMiniRobot, RobotInterface
from dona.robot.expression_manager import ExpressionManager
from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.weather import WeatherSnapshot

logger = logging.getLogger("demo_expressions")

# Canonical demonstration steps across all 15 expression categories + idle,
# wired to real Dona situations (`situations.yaml`) and latency fillers (`fillers.py`).
DEMO_STEPS: list[dict[str, Any]] = [
    {
        "category": "idle",
        "mode": "silent",
        "label": "Living idle motion (subtle breathing + micro-glances + antenna sway)",
    },
    {
        "category": "sees_you",
        "mode": "llm",
        "situation": "sees_you",
        "patience": 90,
        "label": "User enters room or makes eye contact (mmWave radar + Reachy camera)",
        "context": {"trigger": "mmWave presence + Reachy camera face lock"},
        "user_prompt": "[PROACTIVE EVENT] You just spotted me walking into the room. Greet me naturally.",
    },
    {
        "category": "listening",
        "mode": "silent",
        "label": "Attentive listening while user speaks (mic VAD active)",
    },
    {
        "category": "thinking",
        "mode": "filler",
        "filler_tier": "0s",
        "label": "LLM latency mask (pre-recorded 0s filler while LLM thinks)",
    },
    {
        "category": "disagreeing",
        "mode": "llm",
        "situation": "disagreeing_disapproving",
        "label": "User skips a healthy habit (e.g. skipping lunch)",
        "context": {"user_statement": "I'm skipping lunch today"},
        "user_prompt": "I think I'll just skip lunch today.",
    },
    {
        "category": "disapproving",
        "mode": "llm",
        "situation": "late_night_screen",
        "patience": 45,
        "label": "Late-night phone / screen use",
        "context": {"local_time": "02:15", "activity": "scrolling on phone"},
        "user_prompt": "I'm still scrolling on my phone at 2 AM.",
    },
    {
        "category": "embarrassed",
        "mode": "llm",
        "situation": "false_alarm",
        "label": "Flustered recovery after overreacting",
        "context": {"cause": "harmless cologne spray"},
        "user_prompt": "Mom, relax, I just sprayed cologne.",
    },
    {
        "category": "suspicious",
        "mode": "llm",
        "situation": "air_quality_poor",
        "patience": 55,
        "label": "BME680 gas resistance drops gradually (slow curious1 0.7x + hold + side-eye)",
        "context": {"iaq_score": 48, "gas_resistance_kohm": 92.4, "trend": "gradual VOC rise"},
        "user_prompt": "[PROACTIVE EVENT] Gas resistance has drifted down and room air smells suspect. React.",
    },
    {
        "category": "sudden_change",
        "event_type": "surprised",
        "mode": "llm",
        "situation": "temperature_cold",
        "label": "Sudden BME680 temperature drop",
        "context": {"room_temp_c": 16.2, "threshold_low_c": 18.0},
        "user_prompt": "[PROACTIVE EVENT] Room temperature just dropped to 16.2 C. Warn me naturally.",
    },
    {
        "category": "sudden_change",
        "event_type": "fear",
        "mode": "llm",
        "situation": "smoke_spike",
        "patience": 70,
        "label": "Sudden BME680 smoke / VOC spike",
        "context": {"iaq_score": 18, "smoke_alert": True, "gas_resistance_kohm": 28.5},
        "user_prompt": "[PROACTIVE EVENT] Smoke/VOC spike detected! React immediately.",
    },
    {
        "category": "sudden_change",
        "event_type": "furious",
        "mode": "llm",
        "situation": "confirmed_smoking",
        "patience": 25,
        "label": "Confirmed indoor cigarette smoke / vaping",
        "context": {"confirmed_cause": "smoking indoors", "iaq_score": 20},
        "user_prompt": "Fine, I lit a cigarette inside.",
    },
    {
        "category": "sudden_change",
        "event_type": "oops",
        "extra_categories": ["embarrassed"],
        "mode": "llm",
        "situation": "false_alarm",
        "label": "False alarm (perfume / deodorant spray)",
        "context": {"confirmed_cause": "perfume spray"},
        "user_prompt": "It's just perfume, Dona, not smoke!",
    },
    {
        "category": "calming_down",
        "mode": "llm",
        "situation": "calming_down",
        "label": "User says 'calm down, mom'",
        "context": {"user_request": "calm down"},
        "user_prompt": "Calm down, mom, take a deep breath.",
    },
    {
        "category": "funny_idiom",
        "mode": "llm",
        "situation": "weather_chat",
        "rainy_weather": True,
        "force_idiom": True,
        "label": "Rainy outdoor weather chat (Open-Meteo + weather idiom)",
        "context": {"outdoor_condition": "Heavy rain", "temperature_c": 9.5},
        "user_prompt": "How's the weather outside today?",
    },
    {
        "category": "being_late",
        "step": 0,
        "mode": "llm",
        "situation": "punctuality",
        "patience": 80,
        "label": "Being late step 1 (15 min left)",
        "context": {"appointment": "Morning class", "minutes_left": 15},
        "user_prompt": "[PROACTIVE EVENT] My class starts in 15 minutes. Give me a gentle heads-up.",
    },
    {
        "category": "being_late",
        "step": 1,
        "mode": "llm",
        "situation": "punctuality",
        "patience": 60,
        "label": "Being late step 2 (5 min left)",
        "context": {"appointment": "Morning class", "minutes_left": 5},
        "user_prompt": "[PROACTIVE EVENT] Only 5 minutes left before my class. Hurry me out.",
    },
    {
        "category": "being_late",
        "step": 2,
        "mode": "llm",
        "situation": "punctuality",
        "patience": 40,
        "label": "Being late step 3 (departure time)",
        "context": {"appointment": "Morning class", "minutes_left": 0},
        "user_prompt": "[PROACTIVE EVENT] Departure time is right now and I'm still here.",
    },
    {
        "category": "being_late",
        "step": 3,
        "mode": "llm",
        "situation": "punctuality",
        "patience": 20,
        "label": "Being late step 4 (overdue)",
        "context": {"appointment": "Morning class", "minutes_left": -5},
        "user_prompt": "[PROACTIVE EVENT] I am 5 minutes overdue for class and still home!",
    },
    {
        "category": "obeyed",
        "mode": "llm",
        "situation": "user_obeyed",
        "patience": 85,
        "label": "User obeys (opened window / put on sweater / stopped alarm)",
        "context": {"action_taken": "opened the window to air out the room"},
        "user_prompt": "Okay mom, I opened the window!",
    },
    {
        "category": "sad_ignored",
        "mode": "llm",
        "situation": "ignored_no_eye_contact",
        "patience": 30,
        "label": "User in room ignoring Dona (Stage 2 spoken after Stage 1 silent sulk)",
        "context": {"present": True, "eye_contact": False, "sulk_stage": 2},
        "user_prompt": "[PROACTIVE EVENT] I'm in the room but still ignoring you without looking or speaking.",
    },
    {
        "category": "stt_tts_failure",
        "mode": "filler",
        "filler_tier": "stt_failure",
        "label": "STT / TTS failure fallback (pre-recorded stt_failure filler)",
    },
    {
        "category": "morning_alarm",
        "step": 0,
        "mode": "llm",
        "situation": "morning_alarm",
        "patience": 95,
        "label": "Morning alarm (initial ring)",
        "context": {"alarm_label": "Morning wake-up", "alarm_time": "07:30", "ring_count": 1, "snooze_count": 0},
        "user_prompt": "[ALARM EVENT] My morning alarm 'Morning wake-up' (07:30) just started ringing.",
    },
    {
        "category": "morning_alarm",
        "step": 1,
        "mode": "llm",
        "situation": "morning_alarm",
        "patience": 75,
        "label": "Morning alarm (1st snooze)",
        "context": {"alarm_label": "Morning wake-up", "alarm_time": "07:35", "ring_count": 2, "snooze_count": 1},
        "user_prompt": "[ALARM EVENT] Morning wake-up is ringing again after 1 snooze.",
    },
    {
        "category": "morning_alarm",
        "step": 2,
        "mode": "llm",
        "situation": "morning_alarm",
        "patience": 55,
        "label": "Morning alarm (2nd snooze)",
        "context": {"alarm_label": "Morning wake-up", "alarm_time": "07:40", "ring_count": 3, "snooze_count": 2},
        "user_prompt": "[ALARM EVENT] Morning wake-up is ringing again after 2 snoozes.",
    },
    {
        "category": "morning_alarm",
        "step": 3,
        "mode": "llm",
        "situation": "morning_alarm",
        "patience": 35,
        "label": "Morning alarm (3rd snooze)",
        "context": {"alarm_label": "Morning wake-up", "alarm_time": "07:45", "ring_count": 4, "snooze_count": 3},
        "user_prompt": "[ALARM EVENT] Morning wake-up is ringing again after 3 snoozes.",
    },
    {
        "category": "morning_alarm",
        "step": 4,
        "mode": "llm",
        "situation": "morning_alarm",
        "patience": 15,
        "label": "Morning alarm (4th snooze)",
        "context": {"alarm_label": "Morning wake-up", "alarm_time": "07:50", "ring_count": 5, "snooze_count": 4},
        "user_prompt": "[ALARM EVENT] Morning wake-up is ringing after 4 snoozes!",
    },
]


def _make_sample_env(step: dict[str, Any], config: DonaConfig) -> tuple[DonaStateMachine, SensorReading, IAQAssessment, Optional[WeatherSnapshot]]:
    """Construct plausible DonaStateMachine/Sensor/Weather objects for a demo step."""
    state = DonaStateMachine(config=config, patience=int(step.get("patience", 85)))
    ctx = step.get("context") or {}
    temp = float(ctx.get("room_temp_c", 22.5))
    iaq_score = float(ctx.get("iaq_score", 95.0))
    smoke_alert = bool(ctx.get("smoke_alert", False))
    gas_ohm = float(ctx.get("gas_resistance_kohm", 185.0)) * 1000.0
    reading = SensorReading(
        temperature_c=temp,
        humidity_pct=46.0,
        pressure_hpa=1013.0,
        gas_resistance_ohm=gas_ohm,
        present=True,
        timestamp=time.time(),
    )
    iaq = IAQAssessment(
        iaq_score=iaq_score,
        label="poor" if smoke_alert else "excellent",
        gas_baseline_ohm=190_000.0,
        smoke_alert=smoke_alert,
        is_calibrated=True,
    )
    weather: Optional[WeatherSnapshot] = None
    if step.get("rainy_weather"):
        weather = WeatherSnapshot(
            city=config.weather_city or "Local",
            temperature_c=9.5,
            apparent_temperature_c=7.2,
            humidity_pct=88.0,
            precipitation_mm=3.4,
            wind_speed_kmh=18.0,
            condition="heavy rain",
            fetched_at=time.monotonic(),
        )
    return state, reading, iaq, weather


def _resolve_step_speech(
    step: dict[str, Any],
    *,
    config: DonaConfig,
    prompt_builder: PromptBuilder,
    llm: Optional[LLMBackend],
    rng: random.Random,
) -> tuple[str, Optional[str], Optional[str], str]:
    """Return `(mode_summary, idiom_or_none, generated_or_filler_text, mood)` for a demo step."""
    mode = str(step.get("mode", "silent"))
    if mode == "silent":
        return "silent", None, None, "calm"

    if mode == "filler":
        tier = str(step.get("filler_tier", "0s"))
        entries = FILLER_SCRIPTS.get(tier) or FILLER_SCRIPTS["0s"]
        _, line = rng.choice(entries)
        return f"filler[{tier}]", None, line, "calm"

    situation = str(step.get("situation", "general_chat"))
    state, reading, iaq, weather = _make_sample_env(step, config)
    block, chosen_idiom = prompt_builder.build_situation_block(
        situation,
        state=state,
        reading=reading,
        iaq=iaq,
        weather=weather,
        context=step.get("context"),
        force_idiom=bool(step.get("force_idiom", False)),
        rng=rng,
    )
    mode_tag = f"llm[{situation}]"

    if llm is None:
        return mode_tag, chosen_idiom, None, state.current_mood

    system_prompt = build_system_prompt(state, reading, iaq, weather, situation_block=block)
    messages = llm.build_messages(system_prompt, str(step.get("user_prompt") or f"Respond for {situation}."))
    detected_mood = [state.current_mood]
    sentences: list[str] = []
    for sentence in parse_mood_and_stream_sentences(
        llm.stream_tokens(messages),
        on_mood=lambda m: detected_mood.__setitem__(0, m),
    ):
        sentences.append(sentence)
        if len(sentences) >= max(1, int(config.llm_max_sentences)):
            break
    reply = " ".join(sentences).strip()
    if reply:
        prompt_builder.record_spoken(reply)
    return mode_tag, chosen_idiom, reply or "(empty LLM response)", detected_mood[0]


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for the Dona expression demo runner."""
    parser = argparse.ArgumentParser(description="Play each Dona Reachy Mini expression category once.")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved moves and prompts without connecting to Reachy Mini.")
    parser.add_argument("--strict", action="store_true", help="Fail if no Reachy Mini daemon is reachable.")
    parser.add_argument("--category", type=str, default=None, help="Play only the specified expression category.")
    parser.add_argument("--pause", type=float, default=None, help="Seconds to pause between moves.")
    parser.add_argument("--live-llm", action="store_true", help="Generate live dynamic responses via configured LLM + situations.yaml.")
    parser.add_argument("--speak", action="store_true", help="Synthesize and play spoken filler/LLM output via configured TTS.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    """Run all (or filtered) Dona expression demo steps cleanly."""
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    config = DonaConfig.from_env()
    robot: Optional[RobotInterface] = None
    dry_run = bool(args.dry_run)

    if not dry_run:
        real_robot = ReachyMiniRobot(media_backend=config.reachy_media_backend)
        try:
            real_robot.connect()
            robot = real_robot
        except Exception as exc:
            if args.strict:
                logger.error("Failed connecting to Reachy Mini daemon: %s", exc)
                return 1
            logger.warning("Reachy Mini daemon unavailable (%s); continuing in dry-run mode.", exc)
            dry_run = True

    llm: Optional[LLMBackend] = None
    if args.live_llm:
        llm = build_llm_backend(
            backend=config.llm_backend,
            mlx_model=config.llm_model,
            openai_base_url=config.openai_base_url,
            openai_api_key=config.openai_api_key,
            openai_model=config.openai_model,
            max_tokens=config.llm_max_tokens,
            temperature=config.llm_temperature,
        )
        llm.warmup()

    tts: Optional[TTSEngine] = None
    audio_sink: Optional[RobotInterface] = None
    if args.speak:
        tts = build_tts_engine(backend=config.tts_backend, model_repo=config.tts_model, voice=config.tts_voice)
        tts.warmup()
        audio_sink = robot if robot is not None else DesktopFallbackRobot()

    pause_sec = float(args.pause) if args.pause is not None else (0.0 if dry_run else 0.75)

    mgr = ExpressionManager(
        robot=robot,
        config_path=config.expressions_config_path or None,
        primary_dataset=config.emotions_dataset,
        side_eye_dataset=config.side_eye_dataset,
        dry_run=dry_run,
    )
    prompt_builder = PromptBuilder()
    rng = random.Random(42)

    seen_categories: set[str] = set()
    try:
        items = [
            step
            for step in DEMO_STEPS
            if args.category is None or step["category"] == args.category
        ]
        if not items:
            logger.error("No demo steps match category '%s'. Available: %s", args.category, ", ".join(mgr.list_categories()))
            return 2

        for idx, item in enumerate(items, start=1):
            cat = str(item["category"])
            seen_categories.add(cat)
            res = mgr.play(
                cat,
                event_type=item.get("event_type"),
                step=item.get("step"),
                extra_categories=item.get("extra_categories"),
                blocking=True,
            )
            step_desc = ", ".join(
                f"{s.name} ({s.speed:.1f}x + {s.hold_sec:.1f}s hold)" if (s.speed != 1.0 or s.hold_sec > 0.0) else s.name
                for s in res.steps
            )
            mode_tag, idiom, speech_text, mood = _resolve_step_speech(
                item,
                config=config,
                prompt_builder=prompt_builder,
                llm=llm,
                rng=rng,
            )
            extra = f' | spoken="{speech_text}"' if speech_text else ""
            if idiom:
                extra += f' | idiom="{idiom}"'
            print(
                f"[{idx:02d}/{len(items):02d}] {cat:<16} | {item['label']}\n"
                f"          moves=[{step_desc}] | priority={res.priority} | mode={mode_tag}{extra}"
            )
            if tts is not None and audio_sink is not None and speech_text:
                samples, sr = tts.synthesize(speech_text, mood=mood)
                audio_sink.play_audio(samples, sr)
            if pause_sec > 0.0:
                time.sleep(pause_sec)

        mgr.reset_escalation("being_late")
        mgr.reset_escalation("morning_alarm")
        print(f"\nCompleted {len(items)} expression step(s) across {len(seen_categories)} category/categories.")
        return 0
    finally:
        mgr.close()
        if robot is not None:
            robot.close()


if __name__ == "__main__":
    raise SystemExit(main())
