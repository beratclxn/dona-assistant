"""Unit and async integration tests for Dona's dynamic prompt & contextual idiom system."""

from __future__ import annotations

import asyncio
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import io
from pathlib import Path
import random
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.audio.fillers import FILLER_SCRIPTS
from dona.brain.alarms import AlarmItem, motherly_wakeup_line
from dona.brain.persona import build_system_prompt
from dona.brain.prompts import (
    IdiomSelector,
    PromptBuilder,
    classify_weather_idiom_category,
    mood_for_patience,
    patience_tier,
)
from dona.brain.state import DonaStateMachine, ProactiveEvent
from dona.config import DonaConfig
from dona.main import DonaRuntime
from dona.robot.controller import DesktopFallbackRobot
from dona.robot.expression_manager import ExpressionManager
from dona.sensors.iaq import IAQAssessment, make_reading
from dona.sensors.serial_bridge import MockSensorBridge
from dona.sensors.weather import WeatherFetcher, WeatherSnapshot
from dona.web.telemetry import TelemetryHub

EXPECTED_IDIOM_CATEGORIES = (
    "weather_rain_storm",
    "weather_cold",
    "weather_hot_humid",
    "weather_windy",
    "weather_sunny_pleasant",
    "weather_gloomy_fog",
    "health_food_hydration",
    "sleep_wakeup_screen",
    "punctuality_late",
    "smoking_air_safety",
    "stubborn_ignored",
    "pride_praise_affection",
    "calming_false_alarm",
    "mom_wisdom",
)

EXPECTED_SITUATIONS = (
    "sees_you",
    "smoke_spike",
    "air_quality_poor",
    "confirmed_smoking",
    "false_alarm",
    "temperature_cold",
    "temperature_hot",
    "humidity_dry",
    "humidity_damp",
    "hydration_reminder",
    "empty_room",
    "ignored_no_eye_contact",
    "punctuality",
    "morning_alarm",
    "alarm_stopped",
    "alarm_snoozed",
    "alarm_set",
    "alarm_canceled",
    "weather_chat",
    "user_obeyed",
    "calming_down",
    "disagreeing_disapproving",
    "late_night_screen",
    "general_chat",
)


class _FakeStreamingLLM:
    def __init__(self, reply_chunks: list[str]) -> None:
        self.reply_chunks = reply_chunks
        self.captured_system_prompts: list[str] = []
        self.captured_user_prompts: list[str] = []
        self.captured_include_history: list[bool] = []
        self.history: list[dict[str, str]] = []

    def warmup(self) -> None:
        return None

    def build_messages(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        include_history: bool = True,
    ) -> list[dict[str, str]]:
        self.captured_system_prompts.append(system_prompt)
        self.captured_user_prompts.append(user_prompt)
        self.captured_include_history.append(include_history)
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def stream_tokens(self, _messages):
        for tok in self.reply_chunks:
            yield tok

    def record_turn(self, user_text: str, assistant_text: str) -> None:
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": assistant_text})

    def record_proactive(self, assistant_text: str) -> None:
        self.history.append({"role": "assistant", "content": assistant_text})

    def get_history(self) -> list[dict[str, str]]:
        return list(self.history)


class _FakeTTSEngine:
    voice = "fake_voice"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int | None]] = []

    def warmup(self) -> None:
        return None

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        self.calls.append((text, mood, patience))
        return np.zeros(400, dtype=np.float32), 24000


class TestDynamicPromptsAndIdioms(unittest.TestCase):
    def test_idioms_yaml_categories_counts_and_hydration_guard(self) -> None:
        selector = IdiomSelector()
        cats = selector.list_categories()
        for expected in EXPECTED_IDIOM_CATEGORIES:
            self.assertIn(expected, cats, f"Missing idiom category: {expected}")
            self.assertGreaterEqual(len(cats[expected]), 15, f"Category {expected} needs >= 15 idioms")
            self.assertEqual(len(cats[expected]), len(set(cats[expected])), f"Duplicates in {expected}")

        for wisdom in cats["mom_wisdom"]:
            low = wisdom.lower()
            self.assertNotIn("water", low)
            self.assertNotIn("hydrat", low)

    def test_situations_yaml_all_24_and_prompt_building(self) -> None:
        builder = PromptBuilder()
        situations = builder.list_situations()
        for expected in EXPECTED_SITUATIONS:
            self.assertIn(expected, situations, f"Missing situation: {expected}")

        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg)
        reading = make_reading(22.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)
        weather = WeatherSnapshot("Istanbul", 12.0, 10.0, 80.0, 2.5, 14.0, "moderate rain", 0.0)

        for key in EXPECTED_SITUATIONS:
            block, idiom = builder.build_situation_block(
                key,
                state=state,
                reading=reading,
                iaq=iaq,
                weather=weather,
                context={"alarm_label": "Morning", "ring_count": 2, "minutes_left": 2.0, "sample_fact": "ok"},
                force_idiom=True,
                rng=random.Random(42),
            )
            self.assertIn(f"ACTIVE SITUATION DIRECTIVE ({key})", block)
            self.assertIn("Objective:", block)
            self.assertIn("Single-focus rule:", block)
            self.assertIn("Patience calibration", block)
            self.assertIn("sample fact: ok", block)
            self.assertIsNotNone(idiom)

        alarm_block, _ = builder.build_situation_block(
            "morning_alarm",
            state=state,
            context={"alarm_label": "Class", "ring_count": 5, "snooze_count": 4},
            include_idiom=False,
        )
        self.assertIn("Step 5 (rage)", alarm_block)

        late_block, _ = builder.build_situation_block(
            "punctuality",
            state=state,
            context={"appointment_title": "Doctor", "minutes_left": -3.0},
            include_idiom=False,
        )
        self.assertIn("Past due time", late_block)

    def test_idiom_selector_no_consecutive_repeats_and_probability(self) -> None:
        selector = IdiomSelector()
        rng = random.Random(7)

        self.assertIsNone(selector.pick(["weather_rain_storm"], probability=0.0, rng=rng, force=False))
        forced = selector.pick(["weather_rain_storm"], probability=0.0, rng=rng, force=True)
        self.assertIsNotNone(forced)
        assert forced is not None
        self.assertEqual(forced[0], "weather_rain_storm")

        draws: list[str] = []
        for _ in range(50):
            picked = selector.pick(["weather_rain_storm"], probability=1.0, rng=rng, force=True)
            self.assertIsNotNone(picked)
            assert picked is not None
            cat, idiom = picked
            self.assertEqual(cat, "weather_rain_storm")
            draws.append(idiom)

        for prev, nxt in zip(draws, draws[1:]):
            self.assertNotEqual(prev, nxt, "Consecutive repeat detected across draws")

    def test_classify_weather_idiom_category_mappings(self) -> None:
        self.assertIsNone(classify_weather_idiom_category(None))
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 14.0, 12.0, 80.0, 1.2, 10.0, "light rain", 0.0)),
            "weather_rain_storm",
        )
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 5.0, 2.0, 60.0, 0.0, 8.0, "mainly clear", 0.0)),
            "weather_cold",
        )
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 31.0, 34.0, 65.0, 0.0, 5.0, "clear sky", 0.0)),
            "weather_hot_humid",
        )
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 18.0, 16.0, 50.0, 0.0, 35.0, "partly cloudy", 0.0)),
            "weather_windy",
        )
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 16.0, 15.0, 75.0, 0.0, 10.0, "foggy", 0.0)),
            "weather_gloomy_fog",
        )
        self.assertEqual(
            classify_weather_idiom_category(WeatherSnapshot("A", 21.0, 21.0, 45.0, 0.0, 8.0, "clear sky", 0.0)),
            "weather_sunny_pleasant",
        )

    def test_prompt_builder_anti_repetition_and_resolution(self) -> None:
        builder = PromptBuilder()
        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg, patience=50)
        self.assertEqual(patience_tier(85), "high")
        self.assertEqual(patience_tier(50), "medium")
        self.assertEqual(patience_tier(15), "low")

        reading = make_reading(44.0, 45.0, 1013.0, 190_000.0, present=True)
        iaq = IAQAssessment(95.0, "excellent", 190_000.0, False, True)
        state.condition_since["temperature"] = 0.0
        ev = state.evaluate(reading, iaq, now_mono=40.0)
        assert ev is not None
        self.assertEqual(builder.resolve_proactive_situation(ev, reading, cfg), "temperature_hot")

        self.assertEqual(builder.resolve_user_situation("Is it raining outside today?"), "weather_chat")
        self.assertEqual(builder.resolve_user_situation("Calm down mom!", intent="calming_down"), "calming_down")
        self.assertEqual(builder.resolve_user_situation("I'm on my phone at night", intent="disagreeing"), "late_night_screen")
        self.assertEqual(builder.resolve_user_situation("How is your day going?"), "general_chat")

        builder.record_spoken("Oh honey, grab your umbrella before stepping out.")
        block, _ = builder.build_situation_block("weather_chat", state=state, include_idiom=False)
        self.assertIn("AVOID REPEATING RECENT PHRASING", block)
        self.assertIn("grab your umbrella before stepping out", block)

        # Ensure hydration_enabled=False does not leak water/hydration keywords into default prompt.
        prompt_text = build_system_prompt(state, reading, iaq, None).lower()
        self.assertNotIn("water", prompt_text)
        self.assertNotIn("hydrat", prompt_text)

    def test_dynamic_llm_generation_for_alarm_and_chat_and_fillers_intact(self) -> None:
        self.assertEqual(
            set(FILLER_SCRIPTS.keys()),
            {"0s", "4s", "7s", "error", "stt_failure", "wake"},
        )

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = DonaConfig(cache_dir=Path(tmp))
                sensors = MockSensorBridge(warmup_samples=2)
                sensors._emit_once()
                fake_llm = _FakeStreamingLLM(
                    ["[MOOD:worried] Wake up sweetheart, ", "your morning alarm is ringing right now!"]
                )
                runtime = DonaRuntime(
                    config=cfg,
                    robot=DesktopFallbackRobot(),
                    sensors=sensors,
                    weather=WeatherFetcher(lat=cfg.weather_lat, lon=cfg.weather_lon, city="Istanbul"),
                    state=DonaStateMachine(config=cfg),
                    llm=fake_llm,  # type: ignore[arg-type]
                    tts=_FakeTTSEngine(),  # type: ignore[arg-type]
                    stt=None,
                    fillers=None,
                    hub=TelemetryHub(),
                    ui_only=False,
                )
                runtime.expressions.dry_run = True

                alarm = AlarmItem(
                    id="a1",
                    label="Lab",
                    trigger_at=datetime.now() - timedelta(seconds=5),
                    ringing=True,
                    ring_count=2,
                    snooze_count=1,
                )
                await runtime._handle_ringing_alarm(alarm)
                self.assertEqual(len(fake_llm.captured_system_prompts), 1)
                self.assertIn("ACTIVE SITUATION DIRECTIVE (morning_alarm)", fake_llm.captured_system_prompts[0])
                chat_msgs = [m["text"] for m in list(runtime.hub.conversation) if m["role"] == "dona"]
                self.assertTrue(chat_msgs)
                self.assertNotEqual(chat_msgs[-1], motherly_wakeup_line(alarm))
                self.assertIn("Wake up sweetheart", chat_msgs[-1])

                fake_llm.reply_chunks = ["[MOOD:calm] Your 5 minute tea timer is all set, honey."]
                reply = await runtime.handle_web_chat("set a timer for 5 minutes")
                self.assertIn("tea timer", reply)
                self.assertEqual(len(fake_llm.captured_system_prompts), 2)
                self.assertIn("ACTIVE SITUATION DIRECTIVE (alarm_set)", fake_llm.captured_system_prompts[1])
                self.assertIn("5 minutes", fake_llm.captured_system_prompts[1])
                self.assertEqual(len(runtime.alarms.list_active()), 1)

                silent_ev = ProactiveEvent(
                    kind="ignored_no_eye_contact",
                    priority=30,
                    target_mood="worried",
                    escalation_level=1,
                    prompt_hint="Ignored silently",
                    expression_category="sad_ignored",
                    silent_only=True,
                )
                await runtime._handle_proactive_event(silent_ev)
                self.assertEqual(len(fake_llm.captured_system_prompts), 2)

        asyncio.run(_run())

    def test_demo_expressions_aligned_with_situations_and_fillers(self) -> None:
        from scripts.demo_expressions import DEMO_STEPS, main as demo_main

        builder = PromptBuilder()
        valid_situations = set(builder.list_situations())
        mgr = ExpressionManager(robot=None, dry_run=True)
        try:
            valid_categories = set(mgr.list_categories()) | {"idle"}
        finally:
            mgr.close()

        self.assertGreaterEqual(len(DEMO_STEPS), 20)
        for step in DEMO_STEPS:
            self.assertNotIn("line", step, f"Demo step '{step.get('category')}' still hardcodes spoken 'line'")
            label = str(step.get("label", "")).lower()
            self.assertNotIn("pir", label)
            self.assertNotIn("light on at night", label)
            self.assertIn(step["category"], valid_categories)

            mode = step.get("mode")
            self.assertIn(mode, ("silent", "filler", "llm"))
            if mode == "filler":
                self.assertIn(step.get("filler_tier"), FILLER_SCRIPTS)
            elif mode == "llm":
                self.assertIn(step.get("situation"), valid_situations)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = demo_main(["--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Completed 26 expression step(s)", buf.getvalue())

    def test_alarm_ring_escalation_timer_weather_dedup_and_filler_loop(self) -> None:
        from dona.audio.fillers import FillerManager
        from dona.brain.llm import MLXLocalLLM
        import inspect

        cfg_default = DonaConfig()
        self.assertAlmostEqual(cfg_default.llm_temperature, 0.78)
        self.assertAlmostEqual(cfg_default.sees_you_cooldown_sec, 7200.0)
        self.assertAlmostEqual(cfg_default.filler_initial_delay_sec, 4.0)
        self.assertAlmostEqual(cfg_default.filler_repeat_interval_sec, 7.0)

        mlx_src = inspect.getsource(MLXLocalLLM._stream_tokens_impl)
        self.assertIn("top_p=0.92", mlx_src)
        self.assertIn("repetition_penalty=1.12", mlx_src)
        self.assertIn("repetition_context_size=128", mlx_src)

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                cfg = DonaConfig(cache_dir=tmp_path)
                sensors = MockSensorBridge(warmup_samples=2)
                sensors._emit_once()
                fake_llm = _FakeStreamingLLM(["[MOOD:scolding] Turn that timer off right now!"])
                played_wavs: list[str] = []

                class _SpyRobot(DesktopFallbackRobot):
                    def play_wav(self, wav_path: Path) -> None:
                        played_wavs.append(wav_path.name)

                    def play_audio(self, samples: np.ndarray, sample_rate: int) -> None:
                        return None

                fillers = FillerManager(cache_dir=tmp_path, tts=_FakeTTSEngine())  # type: ignore[arg-type]
                for tier, name in (("4s", "4s_a.wav"), ("7s", "7s_a.wav"), ("7s", "7s_b.wav")):
                    p = fillers.filler_dir / name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b"RIFF")
                    fillers._files[tier].append(p)

                runtime = DonaRuntime(
                    config=cfg,
                    robot=_SpyRobot(),
                    sensors=sensors,
                    weather=WeatherFetcher(lat=cfg.weather_lat, lon=cfg.weather_lon, city="Nuremberg"),
                    state=DonaStateMachine(config=cfg),
                    llm=fake_llm,  # type: ignore[arg-type]
                    tts=_FakeTTSEngine(),  # type: ignore[arg-type]
                    stt=None,
                    fillers=fillers,
                    hub=TelemetryHub(),
                    ui_only=False,
                )
                runtime.expressions.dry_run = True
                runtime.weather._cached = WeatherSnapshot("Nuremberg", 5.6, 3.1, 80.0, 0.0, 8.0, "overcast", 0.0)

                # Simulate 4 unanswered repeats of a countdown Timer with snooze_count == 0
                recorded_moves: list[list[str]] = []
                timer_alarm = AlarmItem(
                    id="t1",
                    label="Timer",
                    trigger_at=datetime.now() - timedelta(seconds=5),
                    ringing=True,
                    ring_count=1,
                    snooze_count=0,
                )
                for ring in (1, 2, 3, 4):
                    timer_alarm.ring_count = ring
                    await runtime._handle_ringing_alarm(timer_alarm)
                    lp = runtime.expressions.get_status()["last_played"]
                    recorded_moves.append(list(lp["moves"]))

                # Ring 1..4 must escalate expressions even with snooze_count == 0
                self.assertEqual(recorded_moves[0], ["cheerful1"])
                self.assertIn(recorded_moves[1][0], ("impatient1", "impatient2"))
                self.assertEqual(recorded_moves[2], ["irritated1"])
                self.assertEqual(recorded_moves[3], ["frustrated1"])

                # Patience must have dropped on repeated rings, and target mood escalated cleanly
                self.assertLessEqual(runtime.state.patience, 40)
                self.assertEqual(fake_llm.captured_include_history, [False, False, False, False])
                self.assertIn("Target mood tag to emit first: [MOOD:calm]", fake_llm.captured_system_prompts[0])
                self.assertIn("Target mood tag to emit first: [MOOD:worried]", fake_llm.captured_system_prompts[1])
                self.assertIn("Target mood tag to emit first: [MOOD:anxious]", fake_llm.captured_system_prompts[2])
                self.assertIn("Target mood tag to emit first: [MOOD:scolding]", fake_llm.captured_system_prompts[3])
                for up in fake_llm.captured_user_prompts:
                    self.assertIn("Do NOT say 'wake up'", up)

                # Weather chat should inject Outdoor weather ONCE (no duplicate Verified situation facts entry)
                r, iaq = runtime.get_effective_sensors()
                weather_sys, _ = runtime._build_user_system_prompt("What is the weather outside?", r, iaq, None, None)
                self.assertEqual(weather_sys.count("Nuremberg: overcast, 5.6°C"), 1)

                # Waiting filler loop: silent during initial delay, plays 4s first, repeats 7s until cancelled
                done_fast = asyncio.Event()
                fast_task = asyncio.create_task(
                    runtime._run_waiting_filler_loop(done_fast, initial_delay_sec=0.06, repeat_interval_sec=0.06)
                )
                await asyncio.sleep(0.02)
                done_fast.set()
                await fast_task
                self.assertEqual(played_wavs, [])

                done_slow = asyncio.Event()
                slow_task = asyncio.create_task(
                    runtime._run_waiting_filler_loop(done_slow, initial_delay_sec=0.03, repeat_interval_sec=0.05)
                )
                await asyncio.sleep(0.11)
                done_slow.set()
                await slow_task
                self.assertGreaterEqual(len(played_wavs), 2)
                self.assertEqual(played_wavs[0], "4s_a.wav")
                self.assertTrue(all(w.startswith("7s_") for w in played_wavs[1:]))

        asyncio.run(_run())

    def test_patience_drives_target_mood_and_forwards_to_tts(self) -> None:
        self.assertEqual(mood_for_patience("calm", 90, "general_chat"), "calm")
        self.assertEqual(mood_for_patience("calm", 50, "general_chat"), "worried")
        self.assertEqual(mood_for_patience("calm", 25, "general_chat"), "anxious")
        self.assertEqual(mood_for_patience("calm", 10, "general_chat"), "scolding")

        self.assertEqual(mood_for_patience("worried", 90, "air_quality_poor"), "worried")
        self.assertEqual(mood_for_patience("worried", 50, "air_quality_poor"), "anxious")
        self.assertEqual(mood_for_patience("worried", 20, "air_quality_poor"), "scolding")

        # Softening situations remain calm even when patience is exhausted.
        for sit in ("calming_down", "user_obeyed", "false_alarm"):
            self.assertEqual(mood_for_patience("calm", 10, sit), "calm")

        builder = PromptBuilder()
        cfg = DonaConfig()
        state = DonaStateMachine(config=cfg, patience=10)
        b_gen, _ = builder.build_situation_block("general_chat", state=state, include_idiom=False)
        self.assertIn("Target mood tag to emit first: [MOOD:scolding]", b_gen)

        state.patience = 50
        b_air, _ = builder.build_situation_block("air_quality_poor", state=state, include_idiom=False)
        self.assertIn("Target mood tag to emit first: [MOOD:anxious]", b_air)

        state.patience = 10
        b_calm, _ = builder.build_situation_block("calming_down", state=state, include_idiom=False)
        self.assertIn("Target mood tag to emit first: [MOOD:calm]", b_calm)

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                sensors = MockSensorBridge(warmup_samples=2)
                sensors._emit_once()
                fake_tts = _FakeTTSEngine()
                fake_llm = _FakeStreamingLLM(["[MOOD:worried] What do you need?"])
                low_state = DonaStateMachine(config=DonaConfig(cache_dir=Path(tmp)), patience=22)
                runtime = DonaRuntime(
                    config=low_state.config,
                    robot=DesktopFallbackRobot(),
                    sensors=sensors,
                    weather=WeatherFetcher(lat=cfg.weather_lat, lon=cfg.weather_lon, city="Istanbul"),
                    state=low_state,
                    llm=fake_llm,  # type: ignore[arg-type]
                    tts=fake_tts,  # type: ignore[arg-type]
                    stt=None,
                    fillers=None,
                    hub=TelemetryHub(),
                    ui_only=False,
                )
                runtime.expressions.dry_run = True
                await runtime.handle_web_chat("Hello mom")
                self.assertIn("Target mood tag to emit first: [MOOD:anxious]", fake_llm.captured_system_prompts[0])
                self.assertTrue(fake_tts.calls)
                self.assertEqual(fake_tts.calls[0][2], 22)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
