"""Dona main async orchestrator: Arduino Nano + Reachy Mini + STT/LLM/TTS + Admin UI."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import logging
from pathlib import Path
import re
import socket
import threading
import time
from typing import Any, Optional, Sequence

try:
    import gstreamer_libs  # type: ignore

    gstreamer_libs.setup_python_environment()
except Exception:
    pass

try:
    from reachy_mini import ReachyMiniApp
except Exception:  # pragma: no cover - fallback when reachy_mini is absent
    class ReachyMiniApp:  # type: ignore[no-redef]
        custom_app_url: str | None = None
        dont_start_webserver: bool = False
        request_media_backend: str | None = None

from dona.audio.fillers import FillerManager
from dona.audio.stt import STTEngine, build_stt_engine
from dona.audio.tts import CHATTERBOX_DEFAULT_MODEL, TTSEngine, build_tts_engine, resolve_chatterbox_model
from dona.audio.vad import EnergyVAD
from dona.audio.wakeword import WakeWordGate, is_sleep_phrase
from dona.brain.alarms import AlarmItem, AlarmManager, motherly_wakeup_line, parse_alarm_command, synthesize_alarm_chime
from dona.brain.llm import LLMBackend, build_llm_backend, parse_mood_and_stream_sentences
from dona.brain.persona import build_system_prompt
from dona.brain.prompts import PromptBuilder
from dona.brain.state import DonaStateMachine, ProactiveEvent
from dona.config import DonaConfig
from dona.robot.controller import DesktopFallbackRobot, ReachyMiniRobot, RobotInterface
from dona.robot.expression_manager import ExpressionManager
from dona.robot.face_tracker import FaceTracker
from dona.sensors.calendar_ics import ICSCalendarManager
from dona.sensors.scenarios import ScenarioManager
from dona.sensors.serial_bridge import ArduinoSerialBridge, MockSensorBridge, SensorBridge
from dona.sensors.weather import WeatherFetcher
from dona.web.server import create_admin_app
from dona.web.telemetry import TelemetryHub

logger = logging.getLogger("dona")


def _pick_free_port(host: str, preferred_port: int, attempts: int = 10) -> Optional[int]:
    """Return preferred_port if bindable, else next free port in range."""
    for offset in range(max(1, attempts)):
        candidate = preferred_port + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return None


def parse_schedule_arg(spec: str, now: Optional[datetime] = None) -> tuple[str, datetime]:
    """Parse CLI schedule strings like 'Class in 5 min' or 'Dentist at 14:30'."""
    now = now or datetime.now()
    m_rel = re.match(r"^(.*?)\s+in\s+(\d+)\s*(?:m|min|mins|minutes?)?$", spec.strip(), re.IGNORECASE)
    if m_rel:
        title = m_rel.group(1).strip() or "Appointment"
        mins = int(m_rel.group(2))
        return title, now + timedelta(minutes=mins)

    m_abs = re.match(r"^(.*?)\s+at\s+(\d{1,2}):(\d{2})$", spec.strip(), re.IGNORECASE)
    if m_abs:
        title = m_abs.group(1).strip() or "Appointment"
        hour, minute = int(m_abs.group(2)), int(m_abs.group(3))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due < now:
            due += timedelta(days=1)
        return title, due

    return spec.strip(), now + timedelta(minutes=10)


def discover_local_llm_models(config: DonaConfig) -> list[dict[str, Any]]:
    """List completely cached HuggingFace MLX/chat LLMs plus preset local/Ollama choices."""
    hub_dir = Path.home() / ".cache" / "huggingface" / "hub"
    cached_repos: set[str] = set()
    skip_tokens = (
        "whisper",
        "kokoro",
        "chatterbox",
        "s3tokenizer",
        "tts",
        "woof",
        "gestures",
        "moonshine",
        "sentence-transformers",
        "cactus",
        "needle",
        "whistle",
    )
    if hub_dir.is_dir():
        for entry in hub_dir.iterdir():
            if not entry.is_dir() or not entry.name.startswith("models--"):
                continue
            repo_id = entry.name[len("models--") :].replace("--", "/", 1)
            if any(tok in repo_id.lower() for tok in skip_tokens):
                continue
            snaps = entry / "snapshots"
            blobs = entry / "blobs"
            has_snap = snaps.is_dir() and any(p.is_dir() for p in snaps.iterdir())
            has_incomplete = blobs.is_dir() and any(blobs.glob("*.incomplete"))
            if has_snap and not has_incomplete:
                cached_repos.add(repo_id)

    presets = [
        config.llm_model,
        "mlx-community/Qwen3-4B-4bit",
        "mlx-community/Qwen2.5-3B-Instruct-4bit",
        "mlx-community/Qwen3-8B-4bit",
    ]
    seen_mlx: set[str] = set()
    models: list[dict[str, Any]] = []
    for repo in [*presets, *sorted(cached_repos)]:
        clean = repo.strip()
        if not clean or clean in seen_mlx:
            continue
        seen_mlx.add(clean)
        is_cached = clean in cached_repos
        suffix = " [cached]" if is_cached else " [download]"
        models.append(
            {
                "backend": "mlx",
                "model": clean,
                "cached": is_cached,
                "label": f"MLX: {clean}{suffix}",
            }
        )

    models.append(
        {
            "backend": "openai_compat",
            "model": config.openai_model,
            "cached": True,
            "label": f"Ollama / OpenAI-compat: {config.openai_model}",
        }
    )
    return models


class DonaRuntime:
    """Coordinates sensors, weather, state machine, Reachy Mini, voice pipeline, and Admin UI."""

    def __init__(
        self,
        config: DonaConfig,
        robot: RobotInterface,
        sensors: SensorBridge,
        weather: WeatherFetcher,
        state: DonaStateMachine,
        llm: Optional[LLMBackend],
        tts: Optional[TTSEngine],
        stt: Optional[STTEngine],
        fillers: Optional[FillerManager],
        hub: Optional[TelemetryHub] = None,
        text_only: bool = False,
        ui_only: bool = False,
    ) -> None:
        self.config = config
        self.robot = robot
        self.sensors = sensors
        self.weather = weather
        self.state = state
        self.llm = llm
        self.tts = tts
        self.stt = stt
        self.fillers = fillers
        self.hub = hub or TelemetryHub()
        self.text_only = text_only
        self.ui_only = ui_only

        self.vad = EnergyVAD()
        self.wake_gate = WakeWordGate(
            wake_words=config.wake_words,
            enabled=config.wake_word_enabled,
            conversation_window_sec=config.wake_conversation_window_sec,
        )
        self.scenarios = ScenarioManager()
        self.prompt_builder = PromptBuilder()
        self.alarms = AlarmManager(storage_path=config.cache_dir / "alarms.json")
        self.calendar = ICSCalendarManager(
            config_path=config.cache_dir / "calendar_config.json",
            default_folder=config.ics_folder,
            managed_dir=config.cache_dir / "calendars",
        )
        self.speech_lock = asyncio.Lock()
        self.face_tracker = FaceTracker(
            robot=robot,
            enabled=config.face_tracking_enabled,
            poll_hz=config.face_tracking_hz,
            reappear_sec=config.face_reappear_sec,
        )
        self.expressions = ExpressionManager(
            robot=robot,
            config_path=config.expressions_config_path or None,
            primary_dataset=config.emotions_dataset,
            side_eye_dataset=config.side_eye_dataset,
            dry_run=ui_only,
            gaze_provider=self.face_tracker.get_gaze_target,
        )
        self._stop_event = asyncio.Event()
        self._uvicorn_server = None
        self.last_stt_info: dict[str, Any] = {"text": "", "decision": "idle", "time": ""}
        self._last_system_prompt: str = ""

    def get_effective_sensors(self):
        real_r, real_iaq = self.sensors.get_latest()
        return self.scenarios.get_effective(real_r, real_iaq)

    async def start(self) -> None:
        self.sensors.start()
        self.hub.add_event("system", "Sensor bridge started.")
        if not self.ui_only:
            self.robot.connect()
            if isinstance(self.robot, ReachyMiniRobot):
                self.face_tracker.start()
                if self.config.idle_motion_enabled:
                    self.expressions.start_idle()
            if self.tts is not None:
                await asyncio.to_thread(self.tts.warmup)
            if self.fillers is not None:
                await asyncio.to_thread(self.fillers.prepare)
            if self.llm is not None:
                await asyncio.to_thread(self.llm.warmup)
            if self.stt is not None:
                await asyncio.to_thread(self.stt.warmup)
        await self.weather.get_weather(force=True)
        if self.calendar.status_dict()["enabled"]:
            self.calendar.sync(self.state)

        tasks = [
            asyncio.create_task(self._telemetry_loop(), name="telemetry_loop"),
            asyncio.create_task(self._weather_loop(), name="weather_loop"),
            asyncio.create_task(self._proactive_loop(), name="proactive_loop"),
            asyncio.create_task(self._alarm_loop(), name="alarm_loop"),
            asyncio.create_task(self._calendar_loop(), name="calendar_loop"),
        ]
        if self.config.enable_web_ui:
            tasks.append(asyncio.create_task(self._web_loop(), name="web_loop"))

        if not self.ui_only:
            if self.text_only:
                tasks.append(asyncio.create_task(self._text_loop(), name="text_loop"))
            else:
                tasks.append(asyncio.create_task(self._voice_loop(), name="voice_loop"))

        try:
            await self._stop_event.wait()
        finally:
            if self._uvicorn_server is not None:
                self._uvicorn_server.should_exit = True
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.face_tracker.stop()
            self.expressions.close()
            if not self.ui_only:
                self.robot.close()
            self.sensors.stop()

    def stop(self) -> None:
        self._stop_event.set()

    async def _web_loop(self) -> None:
        import uvicorn

        port = _pick_free_port(self.config.web_host, self.config.web_port)
        if port is None:
            logger.warning("No free port available near %d; Admin Panel disabled.", self.config.web_port)
            return
        if port != self.config.web_port:
            logger.warning(
                "Port %d already in use; starting Admin Panel on http://%s:%d",
                self.config.web_port,
                self.config.web_host,
                port,
            )

        app = create_admin_app(self, self.hub)
        uv_cfg = uvicorn.Config(
            app,
            host=self.config.web_host,
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(uv_cfg)
        self._uvicorn_server = server
        url = f"http://{self.config.web_host}:{port}"
        logger.info("Admin Panel live at %s", url)
        self.hub.add_event("web", f"Admin Panel live at {url}")
        try:
            await server.serve()
        except (OSError, SystemExit) as exc:
            logger.warning("Admin Panel stopped (%s); Dona continues running.", exc)

    async def _telemetry_loop(self) -> None:
        while not self._stop_event.is_set():
            reading, iaq = self.get_effective_sensors()
            self.hub.record_sample(reading, iaq)
            if self.state.detect_sudden_sensor_change(reading) == "surprised":
                self.expressions.play(
                    "sudden_change",
                    patience=self.state.patience,
                    event_type="surprised",
                )
            await asyncio.sleep(1.0)

    async def _weather_loop(self) -> None:
        while not self._stop_event.is_set():
            await asyncio.sleep(900.0)
            await self.weather.get_weather()

    async def _calendar_loop(self) -> None:
        while not self._stop_event.is_set():
            await asyncio.sleep(60.0)
            if self.calendar.status_dict()["enabled"]:
                self.calendar.sync(self.state)

    async def _alarm_loop(self) -> None:
        while not self._stop_event.is_set():
            await asyncio.sleep(1.0)
            if self.speech_lock.locked():
                continue
            due = self.alarms.poll_due(repeat_interval_sec=self.config.alarm_repeat_sec)
            if due is None:
                continue
            async with self.speech_lock:
                await self._handle_ringing_alarm(due)

    async def _handle_ringing_alarm(self, alarm: AlarmItem) -> None:
        mood = self.alarms.mood_for_ring_count(alarm.ring_count)
        self.state.current_mood = mood
        self.sensors.send_mood(mood)
        self.hub.add_event(
            "alarm",
            f"ALARM RINGING: {alarm.label} ({alarm.trigger_at.strftime('%H:%M')}) #{alarm.ring_count}",
            level="warn" if alarm.ring_count < 3 else "danger",
        )

        snooze_step = self.alarms.get_ringing_snooze_count()
        escalation_step = min(4, max(snooze_step, max(0, alarm.ring_count - 1)))
        if alarm.ring_count >= 2:
            self.state.adjust_patience(-20)
        is_timer = "timer" in alarm.label.lower()

        if not self.ui_only and self.llm is not None and self.tts is not None:
            chime, chime_sr = synthesize_alarm_chime(urgent=(alarm.ring_count >= 3 or snooze_step >= 3))
            self.vad.set_speaking(True)
            try:
                self.expressions.play("morning_alarm", patience=self.state.patience, step=escalation_step)
                if len(chime) > 0:
                    await asyncio.to_thread(self.robot.play_audio, chime, chime_sr)

                reading, iaq = self.get_effective_sensors()
                situation_block, chosen_idiom = self.prompt_builder.build_situation_block(
                    "morning_alarm",
                    state=self.state,
                    reading=reading,
                    iaq=iaq,
                    weather=self.weather.latest,
                    target_mood=mood,
                    context={
                        "alarm_label": alarm.label,
                        "alarm_kind": "timer" if is_timer else "alarm",
                        "alarm_time": alarm.trigger_at.strftime("%H:%M"),
                        "ring_count": alarm.ring_count,
                        "snooze_count": snooze_step,
                    },
                )
                sys_prompt = build_system_prompt(
                    self.state,
                    reading,
                    iaq,
                    self.weather.latest,
                    alarms=self.alarms,
                    situation_block=situation_block,
                )
                time_str = alarm.trigger_at.strftime("%H:%M")
                if is_timer:
                    trigger_prompt = (
                        f"[INTERNAL TIMER TRIGGER - DO NOT READ BRACKETS ALOUD] "
                        f"The countdown timer '{alarm.label}' ({time_str}) is STILL ringing "
                        f"(ring #{alarm.ring_count}, snoozes={snooze_step}, required_mood={mood}, "
                        f"patience={self.state.patience}/100). Do NOT say 'wake up'—urgently tell them "
                        f"to check and turn off the timer right now with fresh wording."
                    )
                else:
                    trigger_prompt = (
                        f"[INTERNAL ALARM TRIGGER - DO NOT READ BRACKETS ALOUD] "
                        f"Alert the user about their ringing '{alarm.label}' alarm ({time_str}) — "
                        f"ring #{alarm.ring_count}, snoozes={snooze_step}, required_mood={mood}, "
                        f"patience={self.state.patience}/100. Escalate urgency and avoid repeating earlier rings."
                    )
                await self._generate_and_speak(
                    sys_prompt,
                    trigger_prompt,
                    record_user_text=None,
                    expression_category="morning_alarm",
                    expression_step=escalation_step,
                    used_idiom=chosen_idiom,
                    include_history=False,
                )
            finally:
                self.vad.set_speaking(False, tail_sec=0.35)
            return

        line = motherly_wakeup_line(alarm)
        self.hub.add_chat("dona", line, mood=mood)
        if self.llm is not None:
            self.llm.record_proactive(f"[MOOD:{mood}] {line}")

        if self.ui_only or self.tts is None:
            return

        chime, chime_sr = synthesize_alarm_chime(urgent=(alarm.ring_count >= 3 or snooze_step >= 3))
        self.vad.set_speaking(True)
        try:
            self.expressions.play("morning_alarm", patience=self.state.patience, step=escalation_step)
            if len(chime) > 0:
                await asyncio.to_thread(self.robot.play_audio, chime, chime_sr)
            audio, tts_sr = await asyncio.to_thread(
                self.tts.synthesize,
                line,
                mood,
                patience=self.state.patience,
            )
            if len(audio) > 0:
                await asyncio.to_thread(self.robot.play_audio, audio, tts_sr)
        finally:
            self.vad.set_speaking(False, tail_sec=0.35)

    def execute_alarm_command(self, text: str) -> Optional[dict[str, Any]]:
        cmd = parse_alarm_command(text, has_ringing=self.alarms.has_ringing())
        if cmd is None:
            return None
        act = cmd["action"]
        if act == "stop":
            stopped = self.alarms.dismiss_alarm()
            if not stopped:
                return None
            names = ", ".join(a.label for a in stopped)
            self.state.current_mood = "calm"
            self.sensors.send_mood("calm")
            self.expressions.reset_escalation("morning_alarm")
            self.expressions.play("obeyed", patience=self.state.patience)
            self.hub.add_event("alarm", f"Stopped alarm(s): {names}")
            return {
                "action": "stop",
                "situation": "alarm_stopped",
                "context": {"alarm_labels": names},
                "fallback_reply": f"Good morning sweetheart, I turned off your {names} alarm.",
                "mood": "calm",
                "expression_category": "obeyed",
            }
        if act == "snooze":
            mins = int(cmd.get("minutes", 5))
            snoozed = self.alarms.snooze_alarm(minutes=mins)
            if not snoozed:
                return None
            self.state.adjust_patience(-10)
            next_t = snoozed[0].trigger_at.strftime("%H:%M")
            self.state.current_mood = "calm"
            self.sensors.send_mood("calm")
            self.hub.add_event("alarm", f"Snoozed alarm for {mins} min (next at {next_t})")
            return {
                "action": "snooze",
                "situation": "alarm_snoozed",
                "context": {"snooze_minutes": mins, "next_ring_time": next_t},
                "fallback_reply": f"Alright dear, I snoozed it for {mins} minutes. Next ring at {next_t}.",
                "mood": "worried",
                "expression_category": None,
            }
        if act == "cancel_all":
            cnt = self.alarms.cancel_all()
            self.hub.add_event("alarm", f"Cleared {cnt} alarm(s) by command")
            fallback = (
                f"Done honey, I cleared all {cnt} alarms for you."
                if cnt > 0
                else "You don't have any active alarms right now, sweetheart."
            )
            return {
                "action": "cancel_all",
                "situation": "alarm_canceled",
                "context": {"cleared_count": cnt},
                "fallback_reply": fallback,
                "mood": "calm",
                "expression_category": None,
            }
        if act == "set_at":
            item = self.alarms.add_alarm_at(int(cmd["hour"]), int(cmd["minute"]), label=str(cmd.get("label", "Alarm")))
            t_str = item.trigger_at.strftime("%H:%M")
            self.hub.add_event("alarm", f"Set alarm '{item.label}' for {t_str}")
            return {
                "action": "set_at",
                "situation": "alarm_set",
                "context": {"alarm_label": item.label, "trigger_time": t_str},
                "fallback_reply": f"All set, sweetheart! I'll wake you up at {t_str} for {item.label}.",
                "mood": "calm",
                "expression_category": None,
            }
        if act == "set_in":
            mins = float(cmd["minutes"])
            item = self.alarms.add_timer(mins, label=str(cmd.get("label", "Timer")))
            t_str = item.trigger_at.strftime("%H:%M")
            dur_str = f"{round(mins * 60)} seconds" if mins < 1.0 else f"{mins:g} minutes"
            self.hub.add_event("alarm", f"Set {item.label} for {dur_str} ({t_str})")
            return {
                "action": "set_in",
                "situation": "alarm_set",
                "context": {"alarm_label": item.label, "duration": dur_str, "trigger_time": t_str},
                "fallback_reply": f"Got it honey, I set your {item.label.lower()} for {dur_str}, going off at {t_str}.",
                "mood": "calm",
                "expression_category": None,
            }
        return None

    def try_handle_alarm_command(self, text: str) -> Optional[str]:
        res = self.execute_alarm_command(text)
        return str(res["fallback_reply"]) if res is not None else None

    async def _reply_alarm_command(
        self,
        alarm_res: dict[str, Any],
        user_text: str,
        *,
        on_first_audio=None,
    ) -> str:
        """Speak an alarm command confirmation dynamically via LLM when active, else fallback."""
        if not self.ui_only and self.llm is not None and self.tts is not None:
            reading, iaq = self.get_effective_sensors()
            situation_block, chosen_idiom = self.prompt_builder.build_situation_block(
                str(alarm_res["situation"]),
                state=self.state,
                reading=reading,
                iaq=iaq,
                weather=self.weather.latest,
                context=dict(alarm_res.get("context") or {}),
            )
            sys_prompt = build_system_prompt(
                self.state,
                reading,
                iaq,
                self.weather.latest,
                alarms=self.alarms,
                situation_block=situation_block,
            )
            return await self._generate_and_speak(
                sys_prompt,
                user_text,
                record_user_text=user_text,
                on_first_audio=on_first_audio,
                expression_category=alarm_res.get("expression_category"),
                used_idiom=chosen_idiom,
            )

        reply = str(alarm_res["fallback_reply"])
        self.hub.add_chat("dona", reply, mood=self.state.current_mood)
        if self.llm is not None:
            self.llm.record_turn(user_text, f"[MOOD:{self.state.current_mood}] {reply}")
        if not self.ui_only and self.tts is not None:
            if on_first_audio is not None:
                on_first_audio()
            self.vad.set_speaking(True)
            try:
                audio, sr = await asyncio.to_thread(
                    self.tts.synthesize,
                    reply,
                    str(alarm_res.get("mood") or "calm"),
                    patience=self.state.patience,
                )
                if len(audio) > 0:
                    await asyncio.to_thread(self.robot.play_audio, audio, sr)
            finally:
                self.vad.set_speaking(False, tail_sec=0.35)
        elif on_first_audio is not None:
            on_first_audio()
        return reply

    async def _proactive_loop(self) -> None:
        while not self._stop_event.is_set():
            await asyncio.sleep(2.0)
            if self.speech_lock.locked():
                continue

            reading, iaq = self.get_effective_sensors()
            face_appeared = self.face_tracker.consume_face_appeared()
            sec_since_face = self.face_tracker.seconds_since_face_seen()
            event = self.state.evaluate(
                reading,
                iaq,
                self.weather.latest,
                face_just_appeared=face_appeared,
                seconds_since_face=sec_since_face,
            )
            if event is None:
                continue

            level = "danger" if event.kind == "smoke" else "warn"
            self.hub.add_event(
                event.kind,
                f"Proactive trigger (mood={event.target_mood}, lvl={event.escalation_level})",
                level=level,
            )

            if self.ui_only or self.llm is None:
                self.sensors.send_mood("smoke" if event.kind == "smoke" else event.target_mood)
                if event.silent_only:
                    self.hub.add_event(
                        event.kind,
                        "Silent sulk (body language only, no speech)",
                        level="info",
                    )
                else:
                    self.hub.add_chat("dona", event.prompt_hint, mood=event.target_mood)
                continue

            async with self.speech_lock:
                await self._handle_proactive_event(event)

    async def _handle_proactive_event(self, event: ProactiveEvent) -> None:
        logger.info("Proactive event [%s] mood=%s lvl=%d", event.kind, event.target_mood, event.escalation_level)
        self.sensors.send_mood("smoke" if event.kind == "smoke" else event.target_mood)

        expr_category: Optional[str] = event.expression_category
        expr_event_type: Optional[str] = event.expression_event_type
        expr_step: Optional[int] = None

        if event.kind == "smoke":
            expr_category = "sudden_change"
            expr_event_type = "fear"
        elif event.kind == "air_quality":
            expr_category = "suspicious"
        elif event.kind in ("temperature", "humidity"):
            expr_category = "sudden_change"
            expr_event_type = "surprised"
        elif event.kind == "sees_you":
            expr_category = "sees_you"
        elif event.kind in ("empty_room", "ignored_no_eye_contact"):
            expr_category = "sad_ignored"
            if event.kind == "empty_room":
                self.expressions.reset_escalation("being_late")
        elif event.kind == "punctuality":
            expr_category = "being_late"
            mins_left = event.minutes_left if event.minutes_left is not None else 0.0
            expr_step = self.expressions.being_late_step_for_minutes(mins_left)

        if expr_category is not None:
            self.expressions.play(
                expr_category,
                patience=self.state.patience,
                event_type=expr_event_type,
                step=expr_step,
            )

        if event.silent_only:
            logger.info("Silent proactive expression [%s] (no speech)", event.kind)
            self.hub.add_event(
                event.kind,
                "Silent sulk (body language only — no speech)",
                level="info",
            )
            return

        reading, iaq = self.get_effective_sensors()
        situation_key = self.prompt_builder.resolve_proactive_situation(event, reading, self.config)
        situation_block, chosen_idiom = self.prompt_builder.build_situation_block(
            situation_key,
            state=self.state,
            reading=reading,
            iaq=iaq,
            weather=self.weather.latest,
            context=dict(event.context),
        )
        sys_prompt = build_system_prompt(
            self.state,
            reading,
            iaq,
            self.weather.latest,
            alarms=self.alarms,
            situation_block=situation_block,
        )
        trigger_prompt = f"[INTERNAL SENSOR ALERT - DO NOT READ BRACKETS ALOUD] {event.prompt_hint}"
        await self._generate_and_speak(
            sys_prompt,
            trigger_prompt,
            record_user_text=None,
            expression_category=expr_category,
            expression_event_type=expr_event_type,
            expression_step=expr_step,
            used_idiom=chosen_idiom,
        )

    def _resolve_user_expression_hints(self, user_text: str) -> tuple[Optional[str], Optional[str], Optional[list[str]]]:
        """Determine immediate and reply-sync expressions from user text cues."""
        cleared = self.state.process_user_acknowledgement(user_text)
        intent = self.state.classify_user_intent(user_text)

        if intent == "false_alarm":
            self.expressions.play(
                "sudden_change",
                patience=self.state.patience,
                event_type="oops",
                extra_categories=["embarrassed"],
            )
            return "embarrassed", None, None
        if intent == "furious_smoking":
            self.expressions.play(
                "sudden_change",
                patience=self.state.patience,
                event_type="furious",
            )
            return "sudden_change", "furious", None
        if intent == "calming_down":
            self.expressions.play("calming_down", patience=self.state.patience)
            return "calming_down", None, None
        if cleared:
            if "punctuality" in cleared:
                self.expressions.reset_escalation("being_late")
            self.expressions.play("obeyed", patience=self.state.patience)
            return "obeyed", None, None
        if intent == "disagreeing":
            return "disagreeing", None, None
        return None, None, None

    def _build_user_system_prompt(
        self,
        user_text: str,
        reading,
        iaq,
        expr_cat: Optional[str],
        expr_ev: Optional[str],
    ) -> tuple[str, Optional[str]]:
        """Resolve conversational situation + contextual idiom into a full system prompt."""
        intent: Optional[str] = None
        cleared: tuple[str, ...] = ()
        if expr_cat == "embarrassed":
            intent = "false_alarm"
        elif expr_cat == "sudden_change" and expr_ev == "furious":
            intent = "furious_smoking"
        elif expr_cat == "calming_down":
            intent = "calming_down"
        elif expr_cat == "obeyed":
            cleared = ("obeyed",)
        elif expr_cat == "disagreeing":
            intent = "disagreeing"

        situation_key = self.prompt_builder.resolve_user_situation(user_text, intent=intent, cleared=cleared)
        situation_block, chosen_idiom = self.prompt_builder.build_situation_block(
            situation_key,
            state=self.state,
            reading=reading,
            iaq=iaq,
            weather=self.weather.latest,
        )
        sys_prompt = build_system_prompt(
            self.state,
            reading,
            iaq,
            self.weather.latest,
            alarms=self.alarms,
            situation_block=situation_block,
        )
        return sys_prompt, chosen_idiom

    async def handle_web_chat(self, user_text: str) -> str:
        """Handle a message submitted from the Admin Panel chat box."""
        self.state.note_user_attention()
        expr_cat, expr_ev, _ = self._resolve_user_expression_hints(user_text)
        self.hub.add_chat("user", user_text)

        alarm_res = self.execute_alarm_command(user_text)
        if alarm_res is not None:
            async with self.speech_lock:
                return await self._reply_alarm_command(alarm_res, user_text)

        if self.ui_only or self.llm is None:
            r, iaq = self.get_effective_sensors()
            if r is not None and iaq is not None:
                reply = (
                    f"Oh honey, Mama is watching! Room is {r.temperature_c:.1f} C, "
                    f"humidity {r.humidity_pct:.0f}%, air quality {iaq.iaq_score:.0f}/100 ({iaq.label})."
                )
            else:
                reply = "Oh sweetheart, I hear you! Waiting on sensor telemetry right now."
            self.hub.add_chat("dona", reply, mood=self.state.current_mood)
            return reply

        async with self.speech_lock:
            reading, iaq = self.get_effective_sensors()
            sys_prompt, chosen_idiom = self._build_user_system_prompt(user_text, reading, iaq, expr_cat, expr_ev)
            return await self._generate_and_speak(
                sys_prompt,
                user_text,
                record_user_text=user_text,
                expression_category=expr_cat,
                expression_event_type=expr_ev,
                used_idiom=chosen_idiom,
            )

    async def _voice_loop(self) -> None:
        if self.wake_gate.enabled:
            mode_desc = (
                "strict (every request)"
                if self.wake_gate.conversation_window_sec <= 0.0
                else f"{self.wake_gate.conversation_window_sec:.0f}s follow-up window"
            )
            logger.info(
                "Dona is listening (wake words=%s, mode=%s). Ctrl+C to quit.",
                ", ".join(self.wake_gate.wake_words),
                mode_desc,
            )
        else:
            logger.info("Dona is listening (wake-word gate OFF — always listening). Ctrl+C to quit.")
        while not self._stop_event.is_set():
            chunk = await asyncio.to_thread(self.robot.read_mic_16k)
            if chunk is None:
                await asyncio.sleep(0.01)
                continue
            if self.speech_lock.locked():
                continue

            ev = self.vad.process_chunk(chunk)
            if ev.speech_started:
                if not self.wake_gate.enabled or self.wake_gate.is_awake():
                    self.sensors.send_mood("listening")
                    self.expressions.play("listening", patience=self.state.patience)
            elif ev.utterance_audio is not None:
                async with self.speech_lock:
                    await self._handle_user_audio(ev.utterance_audio)

    async def _play_failure_fallback(self, tier: str = "stt_failure") -> None:
        """Play STT/TTS failure expression together with a pre-recorded fallback audio line."""
        self.expressions.play("stt_tts_failure", patience=self.state.patience)
        if self.fillers is None:
            return
        wav = self.fillers.get_random_wav(tier) or self.fillers.get_random_wav("error")
        if wav is not None:
            await asyncio.to_thread(self.robot.play_wav, wav)

    async def _handle_user_audio(self, audio_16k) -> None:
        assert self.stt is not None
        t0 = time.monotonic()
        self.vad.set_speaking(True)
        first_real_audio = asyncio.Event()
        filler_tasks: list[asyncio.Task[None]] = []
        did_speak = False

        try:
            user_text = await asyncio.to_thread(self.stt.transcribe, audio_16k)
            stt_ms = (time.monotonic() - t0) * 1000.0
            self.hub.update_metrics(stt_ms=stt_ms)
            logger.info("Heard (STT %.0f ms): %s", stt_ms, user_text)
            if not user_text:
                # Only play fallback when wake-word gate is off or already listening (never on background noise).
                if not self.wake_gate.enabled or self.wake_gate.is_awake():
                    self.last_stt_info = {
                        "text": "",
                        "decision": "empty_transcript",
                        "time": datetime.now().strftime("%H:%M:%S"),
                    }
                    did_speak = True
                    await self._play_failure_fallback("stt_failure")
                return

            if self.alarms.has_ringing():
                ring_res = self.execute_alarm_command(user_text)
                if ring_res is not None:
                    self.last_stt_info = {
                        "text": user_text,
                        "decision": "alarm_control",
                        "time": datetime.now().strftime("%H:%M:%S"),
                    }
                    self.hub.add_chat("user", user_text)
                    did_speak = True
                    await self._reply_alarm_command(ring_res, user_text, on_first_audio=first_real_audio.set)
                    return

            decision = self.wake_gate.check(user_text)
            self.last_stt_info = {
                "text": user_text,
                "decision": decision.reason if decision.accepted else "ignored",
                "time": datetime.now().strftime("%H:%M:%S"),
            }
            if not decision.accepted:
                logger.info("Ignored (no wake word): %s", user_text)
                self.hub.add_event("wake", f"Ignored background speech: {user_text[:60]}")
                return

            self.state.note_user_attention()
            did_speak = True

            if decision.wake_only:
                self.sensors.send_mood("listening")
                self.expressions.play("listening", patience=self.state.patience)
                self.hub.add_chat("user", user_text)
                wake_wav = self.fillers.get_random_wav("wake") if self.fillers is not None else None
                if wake_wav is not None:
                    await asyncio.to_thread(self.robot.play_wav, wake_wav)
                elif self.tts is not None:
                    audio, sr = await asyncio.to_thread(
                        self.tts.synthesize,
                        "Yes, honey? Dona is right here, listening!",
                        "calm",
                        patience=self.state.patience,
                    )
                    if len(audio) > 0:
                        await asyncio.to_thread(self.robot.play_audio, audio, sr)
                self.hub.add_chat("dona", "Yes, honey? Dona is right here, listening!", mood="calm")
                self.wake_gate.mark_wake_only()
                self.hub.add_event("wake", "Wake word heard — listening for your request.")
                return

            filler_tasks = [asyncio.create_task(self._run_waiting_filler_loop(first_real_audio))]
            # Mask STT/LLM latency with a thoughtful expression until the first TTS audio arrives.
            self.expressions.play("thinking", patience=self.state.patience)

            prompt_text = decision.cleaned_text
            self.hub.add_chat("user", prompt_text)
            expr_cat, expr_ev, _ = self._resolve_user_expression_hints(prompt_text)

            alarm_res = self.execute_alarm_command(prompt_text)
            if alarm_res is not None:
                await self._reply_alarm_command(alarm_res, prompt_text, on_first_audio=first_real_audio.set)
                if self.wake_gate.conversation_window_sec > 0.0:
                    self.wake_gate.mark_active()
                else:
                    self.wake_gate.sleep()
                return

            reading, iaq = self.get_effective_sensors()
            sys_prompt, chosen_idiom = self._build_user_system_prompt(prompt_text, reading, iaq, expr_cat, expr_ev)

            await self._generate_and_speak(
                sys_prompt,
                prompt_text,
                record_user_text=prompt_text,
                on_first_audio=first_real_audio.set,
                expression_category=expr_cat,
                expression_event_type=expr_ev,
                used_idiom=chosen_idiom,
            )
            if is_sleep_phrase(user_text):
                self.wake_gate.sleep()
                self.hub.add_event("wake", "Dona went back to sleep (user goodbye).")
            elif self.wake_gate.conversation_window_sec > 0.0:
                self.wake_gate.mark_active()
            else:
                self.wake_gate.sleep()
        except Exception as exc:
            logger.exception("Voice turn failed: %s", exc)
            self.hub.add_event("error", f"Voice turn failed: {exc}", level="danger")
            first_real_audio.set()
            did_speak = True
            await self._play_failure_fallback("stt_failure")
        finally:
            first_real_audio.set()
            for ft in filler_tasks:
                ft.cancel()
            if filler_tasks:
                await asyncio.gather(*filler_tasks, return_exceptions=True)
            self.vad.set_speaking(False, tail_sec=0.35 if did_speak else 0.0)

    def get_llm_inspection(self) -> dict[str, Any]:
        reading, iaq = self.get_effective_sensors()
        live_prompt = build_system_prompt(self.state, reading, iaq, self.weather.latest, alarms=self.alarms)
        return {
            "system_prompt": live_prompt,
            "last_used_prompt": self._last_system_prompt or live_prompt,
            "history": self.llm.get_history() if self.llm is not None else [],
            "config": {
                "model": getattr(self.llm, "model_repo", getattr(self.llm, "model", self.config.llm_model))
                if self.llm is not None
                else "disabled",
                "temperature": self.config.llm_temperature,
                "max_tokens": self.config.llm_max_tokens,
                "max_sentences": self.config.llm_max_sentences,
                "extra_instructions": self.config.extra_instructions,
            },
        }

    def update_llm_config(
        self,
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        max_sentences: Optional[int] = None,
        extra_instructions: Optional[str] = None,
    ) -> dict[str, Any]:
        if temperature is not None:
            self.config.llm_temperature = max(0.0, min(1.5, float(temperature)))
            if self.llm is not None and hasattr(self.llm, "temperature"):
                self.llm.temperature = self.config.llm_temperature  # type: ignore[attr-defined]
        if max_tokens is not None:
            self.config.llm_max_tokens = max(20, min(512, int(max_tokens)))
            if self.llm is not None and hasattr(self.llm, "max_tokens"):
                self.llm.max_tokens = self.config.llm_max_tokens  # type: ignore[attr-defined]
        if max_sentences is not None:
            self.config.llm_max_sentences = max(1, min(6, int(max_sentences)))
        if extra_instructions is not None:
            self.config.extra_instructions = extra_instructions.strip()
        self.hub.add_event("llm", "Updated LLM parameters from Admin UI.")
        return self.get_llm_inspection()["config"]

    async def handle_puppet_speak(
        self,
        text: str,
        mood: str = "calm",
        gesture: Optional[str] = None,
    ) -> dict[str, Any]:
        clean = text.strip()
        mood_clean = mood.strip().lower()
        if mood_clean not in ("calm", "worried", "anxious", "scolding"):
            mood_clean = "calm"
        self.state.current_mood = mood_clean
        self.sensors.send_mood(mood_clean)
        chosen_gesture = gesture.strip() if gesture and gesture.strip() else mood_clean
        self.hub.add_chat("dona", clean, mood=mood_clean)
        self.hub.add_event("puppet", f"Puppet speak [{mood_clean}/{chosen_gesture}]: {clean[:60]}")

        if self.ui_only or self.tts is None:
            await asyncio.to_thread(self.robot.gesture, chosen_gesture)
            return {"ok": True, "spoken": False, "mood": mood_clean, "text": clean}

        async with self.speech_lock:
            self.vad.set_speaking(True)
            try:
                await asyncio.to_thread(self.robot.gesture, chosen_gesture)
                audio, sr = await asyncio.to_thread(
                    self.tts.synthesize,
                    clean,
                    mood_clean,
                    patience=self.state.patience,
                )
                if len(audio) > 0:
                    await asyncio.to_thread(self.robot.play_audio, audio, sr)
            finally:
                self.vad.set_speaking(False, tail_sec=0.35)
                await asyncio.to_thread(self.robot.gesture, "calm_idle")
        return {"ok": True, "spoken": True, "mood": mood_clean, "text": clean}

    async def switch_tts(self, backend: str, voice: str) -> dict[str, Any]:
        clean_backend = backend.strip().lower() or self.config.tts_backend
        clean_voice = voice.strip() or self.config.tts_voice
        if clean_backend in ("chatterbox", "chatterbox_turbo", "chatterbox_mlx"):
            target_model = resolve_chatterbox_model("", clean_voice)
        elif clean_backend == "woof":
            target_model = "LoyalAI/Underdog-Woof"
        elif clean_backend == "kokoro":
            target_model = "mlx-community/Kokoro-82M-bf16"
        elif clean_backend == "auto":
            target_model = CHATTERBOX_DEFAULT_MODEL
        else:
            target_model = self.config.tts_model

        if self.ui_only or self.tts is None:
            self.config.tts_backend = clean_backend
            self.config.tts_model = target_model
            self.config.tts_voice = clean_voice
            self.hub.set_system_info(tts_backend=f"{clean_backend} (ui-only)")
            self.hub.add_event("tts", f"TTS preset set to {clean_backend}/{clean_voice}")
            return {"ok": True, "backend": clean_backend, "voice": clean_voice, "model": target_model}

        try:
            new_tts = build_tts_engine(
                clean_backend,
                target_model,
                clean_voice,
                ref_audio=self.config.tts_ref_audio,
            )
            await asyncio.to_thread(new_tts.warmup)
        except Exception as exc:
            logger.exception("Failed switching TTS to %s/%s: %s", clean_backend, clean_voice, exc)
            self.hub.add_event("tts", f"TTS switch failed ({clean_backend}/{clean_voice}): {exc}", level="danger")
            return {"ok": False, "error": str(exc)}

        async with self.speech_lock:
            self.tts = new_tts
            if self.fillers is not None:
                self.fillers.tts = new_tts
            self.config.tts_backend = clean_backend
            self.config.tts_model = target_model
            self.config.tts_voice = clean_voice
        cls_name = type(new_tts).__name__
        self.hub.set_system_info(tts_backend=cls_name)
        self.hub.add_event("tts", f"Switched TTS engine to {cls_name} ({clean_voice})")
        return {"ok": True, "backend": clean_backend, "voice": clean_voice, "model": target_model, "class": cls_name}

    async def switch_llm(self, backend: str, model: str) -> dict[str, Any]:
        clean_backend = backend.strip().lower() or self.config.llm_backend
        if clean_backend not in ("auto", "mlx", "openai_compat"):
            return {"ok": False, "error": f"Unsupported LLM backend: {clean_backend}"}
        clean_model = model.strip()
        if not clean_model:
            return {"ok": False, "error": "Model name cannot be empty"}

        next_mlx_model = clean_model if clean_backend in ("auto", "mlx") else self.config.llm_model
        next_openai_model = clean_model if clean_backend == "openai_compat" else self.config.openai_model

        if self.ui_only or self.llm is None:
            self.config.llm_backend = clean_backend
            self.config.llm_model = next_mlx_model
            self.config.openai_model = next_openai_model
            self.hub.set_system_info(llm_backend=f"{clean_backend} (ui-only)", llm_model=clean_model)
            self.hub.add_event("llm", f"LLM preset set to {clean_backend}/{clean_model}")
            return {"ok": True, "backend": clean_backend, "model": clean_model}

        try:
            new_llm = build_llm_backend(
                backend=clean_backend,
                mlx_model=next_mlx_model,
                openai_base_url=self.config.openai_base_url,
                openai_api_key=self.config.openai_api_key,
                openai_model=next_openai_model,
                max_tokens=self.config.llm_max_tokens,
                temperature=self.config.llm_temperature,
            )
            await asyncio.to_thread(new_llm.warmup)
        except Exception as exc:
            logger.exception("Failed switching LLM to %s/%s: %s", clean_backend, clean_model, exc)
            self.hub.add_event("llm", f"LLM switch failed ({clean_backend}/{clean_model}): {exc}", level="danger")
            return {"ok": False, "error": str(exc)}

        async with self.speech_lock:
            if self.llm is not None:
                new_llm.history = self.llm.get_history()
            self.llm = new_llm
            self.config.llm_backend = clean_backend
            self.config.llm_model = next_mlx_model
            self.config.openai_model = next_openai_model
        cls_name = type(new_llm).__name__
        self.hub.set_system_info(llm_backend=cls_name, llm_model=clean_model)
        self.hub.add_event("llm", f"Switched LLM engine to {cls_name} ({clean_model})")
        return {"ok": True, "backend": clean_backend, "model": clean_model, "class": cls_name}

    async def _run_waiting_filler_loop(
        self,
        first_real_audio: asyncio.Event,
        *,
        initial_delay_sec: Optional[float] = None,
        repeat_interval_sec: Optional[float] = None,
    ) -> None:
        """Wait quietly during fast turns; play 4s filler, then repeat every 7s until audio starts."""
        initial_delay = max(
            0.0,
            float(self.config.filler_initial_delay_sec if initial_delay_sec is None else initial_delay_sec),
        )
        repeat_interval = max(
            0.05,
            float(self.config.filler_repeat_interval_sec if repeat_interval_sec is None else repeat_interval_sec),
        )
        try:
            await asyncio.wait_for(first_real_audio.wait(), timeout=initial_delay)
            return
        except asyncio.TimeoutError:
            pass

        last_wav: Optional[Path] = None
        step_idx = 0
        while not first_real_audio.is_set() and self.fillers is not None:
            tier = "4s" if step_idx == 0 else "7s"
            wav = self.fillers.get_random_wav(tier, exclude=last_wav)
            if wav is None and tier == "7s":
                wav = self.fillers.get_random_wav("4s", exclude=last_wav)
            if wav is not None and not first_real_audio.is_set():
                last_wav = wav
                logger.debug("Playing %s waiting filler: %s", tier, wav.name)
                await asyncio.to_thread(self.robot.play_wav, wav)
            step_idx += 1
            if first_real_audio.is_set():
                break
            try:
                await asyncio.wait_for(first_real_audio.wait(), timeout=repeat_interval)
                return
            except asyncio.TimeoutError:
                pass

    async def _generate_and_speak(
        self,
        system_prompt: str,
        user_prompt: str,
        record_user_text: Optional[str],
        on_first_audio=None,
        expression_category: Optional[str] = None,
        expression_event_type: Optional[str] = None,
        expression_step: Optional[int] = None,
        used_idiom: Optional[str] = None,
        include_history: bool = True,
    ) -> str:
        """Stream LLM tokens -> sentences -> TTS audio -> Reachy speaker."""
        assert self.llm is not None and self.tts is not None
        self._last_system_prompt = system_prompt
        messages = self.llm.build_messages(system_prompt, user_prompt, include_history=include_history)
        active_mood = self.state.current_mood
        spoken_sentences: list[str] = []
        loop = asyncio.get_running_loop()
        sentence_q: asyncio.Queue[Optional[str]] = asyncio.Queue()

        llm_start = time.monotonic()
        token_stats = {"count": 0, "ttft_ms": None}

        def _on_mood(mood: str) -> None:
            nonlocal active_mood
            if mood in ("calm", "worried", "anxious", "scolding"):
                active_mood = mood
                self.state.current_mood = mood
                self.sensors.send_mood(mood)

        def _counted_tokens():
            for tok in self.llm.stream_tokens(messages):
                if token_stats["count"] == 0:
                    token_stats["ttft_ms"] = (time.monotonic() - llm_start) * 1000.0
                token_stats["count"] += 1
                yield tok

        max_sentences = max(1, int(getattr(self.config, "llm_max_sentences", 2)))

        def _producer() -> None:
            emitted = 0
            try:
                for sentence in parse_mood_and_stream_sentences(_counted_tokens(), on_mood=_on_mood):
                    loop.call_soon_threadsafe(sentence_q.put_nowait, sentence)
                    emitted += 1
                    if emitted >= max_sentences:
                        break
            except Exception as exc:
                logger.error("LLM streaming error: %s", exc)
                self.hub.add_event("llm", f"Streaming error: {exc}", level="danger")
                loop.call_soon_threadsafe(sentence_q.put_nowait, "__ERROR__")
            finally:
                loop.call_soon_threadsafe(sentence_q.put_nowait, None)

        producer_task = asyncio.create_task(asyncio.to_thread(_producer))
        first_chunk_sent = False
        tts_total_ms = 0.0

        self.vad.set_speaking(True)
        try:
            while True:
                sentence = await sentence_q.get()
                if sentence is None:
                    break
                if sentence == "__ERROR__":
                    if on_first_audio is not None:
                        on_first_audio()
                    await self._play_failure_fallback("error")
                    break

                if len(spoken_sentences) >= max_sentences:
                    continue

                spoken_sentences.append(sentence)
                t_tts = time.monotonic()
                try:
                    audio, sr = await asyncio.to_thread(
                        self.tts.synthesize,
                        sentence,
                        active_mood,
                        patience=self.state.patience,
                    )
                except Exception as exc:
                    logger.warning("TTS synthesis failed: %s", exc)
                    self.hub.add_event("tts", f"TTS synthesis failed: {exc}", level="danger")
                    if on_first_audio is not None:
                        on_first_audio()
                    await self._play_failure_fallback("error")
                    break
                tts_total_ms += (time.monotonic() - t_tts) * 1000.0
                if not first_chunk_sent:
                    first_chunk_sent = True
                    if on_first_audio is not None:
                        on_first_audio()
                    reply_cat = expression_category or self.state.classify_reply_expression(
                        sentence, record_user_text or ""
                    )
                    if reply_cat is None and used_idiom and active_mood == "calm":
                        idiom_words = {
                            w.strip(".,!?'\"") for w in used_idiom.lower().split() if len(w.strip(".,!?'\"")) >= 5
                        }
                        if idiom_words and any(w in sentence.lower() for w in idiom_words):
                            reply_cat = "funny_idiom"
                    if reply_cat is None:
                        reply_cat = (
                            "disapproving"
                            if active_mood == "scolding"
                            else "embarrassed"
                            if active_mood in ("worried", "anxious")
                            else "sees_you"
                        )
                    self.expressions.play(
                        reply_cat,
                        patience=self.state.patience,
                        event_type=expression_event_type if reply_cat == expression_category else None,
                        step=expression_step if reply_cat == expression_category else None,
                    )
                if len(audio) > 0:
                    print(f"Dona [{active_mood}]: {sentence}")
                    await asyncio.to_thread(self.robot.play_audio, audio, sr)
                else:
                    logger.warning("TTS returned empty audio for sentence; playing failure fallback.")
                    await self._play_failure_fallback("error")
        finally:
            await producer_task
            self.vad.set_speaking(False, tail_sec=0.35)

        llm_elapsed = max(0.001, time.monotonic() - llm_start)
        tok_s = token_stats["count"] / llm_elapsed if token_stats["count"] else None
        self.hub.update_metrics(
            llm_ttft_ms=token_stats["ttft_ms"],
            llm_tok_s=tok_s,
            tts_ms=tts_total_ms if spoken_sentences else None,
            increment_turns=bool(spoken_sentences),
        )

        full_reply = " ".join(spoken_sentences)
        if full_reply:
            self.prompt_builder.record_spoken(full_reply)
            self.hub.add_chat("dona", full_reply, mood=active_mood)
            if record_user_text:
                self.llm.record_turn(record_user_text, f"[MOOD:{active_mood}] {full_reply}")
            else:
                self.llm.record_proactive(f"[MOOD:{active_mood}] {full_reply}")
        return full_reply

    async def _text_loop(self) -> None:
        print(
            "\nDona text mode ready! Commands: /status, /smoke, /clear, /hot, /away, /back, /quit\n"
        )
        while not self._stop_event.is_set():
            try:
                user_text = await asyncio.to_thread(input, "You > ")
            except (EOFError, KeyboardInterrupt):
                self.stop()
                break

            cmd = user_text.strip()
            if not cmd:
                continue
            if cmd == "/quit":
                self.stop()
                break
            if cmd == "/status":
                r, iaq = self.sensors.get_latest()
                print(f"Reading: {r}\nIAQ: {iaq}\nMood: {self.state.current_mood}")
                continue
            if cmd == "/water":
                self.state.process_user_acknowledgement("I drank water")
                print("Hydration timer reset.")
                continue
            if isinstance(self.sensors, MockSensorBridge):
                if cmd == "/smoke":
                    self.sensors.simulate_smoke(True)
                    print("Mock smoke spike enabled.")
                    continue
                if cmd == "/clear":
                    self.sensors.simulate_smoke(False)
                    self.sensors.simulate_hot(False)
                    print("Mock hazards cleared.")
                    continue
                if cmd == "/hot":
                    self.sensors.simulate_hot(True)
                    print("Mock high temperature enabled.")
                    continue
                if cmd == "/away":
                    self.sensors.simulate_present(False)
                    print("Mock radar: room empty.")
                    continue
                if cmd == "/back":
                    self.sensors.simulate_present(True)
                    print("Mock radar: user present.")
                    continue

            self.state.note_user_attention()
            self.hub.add_chat("user", cmd)
            async with self.speech_lock:
                expr_cat, expr_ev, _ = self._resolve_user_expression_hints(cmd)
                reading, iaq = self.get_effective_sensors()
                sys_prompt, chosen_idiom = self._build_user_system_prompt(cmd, reading, iaq, expr_cat, expr_ev)
                await self._generate_and_speak(
                    sys_prompt,
                    cmd,
                    record_user_text=cmd,
                    expression_category=expr_cat,
                    expression_event_type=expr_ev,
                    used_idiom=chosen_idiom,
                )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dona — Motherlike Home Assistant for Reachy Mini")
    parser.add_argument("--no-robot", action="store_true", help="Use host mic/speaker instead of Reachy Mini")
    parser.add_argument("--mock-sensors", action="store_true", help="Simulate BME680 + HLK-LD2410C without Arduino")
    parser.add_argument("--text", action="store_true", help="Type messages in terminal instead of using STT")
    parser.add_argument("--demo-fast", action="store_true", help="Use shortened timers for live demos")
    parser.add_argument("--ui-only", action="store_true", help="Start Admin Panel + sensors without loading LLM/STT/TTS")
    parser.add_argument("--no-ui", action="store_true", help="Disable Web Admin Panel server")
    parser.add_argument("--no-wake-word", action="store_true", help="Always respond without requiring wake word 'Dona'")
    parser.add_argument("--port", type=int, default=None, help="Admin Panel port (default 8765)")
    parser.add_argument(
        "--schedule",
        action="append",
        default=[],
        help="Add a schedule reminder, e.g. 'Class in 5 min' or 'Dentist at 14:30'",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser.parse_args()


def build_runtime(
    config: DonaConfig,
    *,
    no_robot: bool = False,
    mock_sensors: bool = False,
    text_only: bool = False,
    ui_only: bool = False,
    demo_fast: bool = False,
    schedules: Sequence[str] = (),
    external_mini: Any = None,
) -> DonaRuntime:
    """Construct a wired DonaRuntime for CLI or ReachyMiniApp execution."""
    if demo_fast:
        config.apply_demo_fast_mode()

    sensors: SensorBridge = (
        MockSensorBridge()
        if mock_sensors
        else ArduinoSerialBridge(
            port=config.serial_port,
            baud=config.serial_baud,
            temp_offset_c=config.temp_offset_c,
        )
    )
    robot: RobotInterface = (
        DesktopFallbackRobot()
        if (no_robot or ui_only)
        else ReachyMiniRobot(media_backend=config.reachy_media_backend, external_mini=external_mini)
    )
    weather = WeatherFetcher(lat=config.weather_lat, lon=config.weather_lon, city=config.weather_city)
    state = DonaStateMachine(config=config)
    if demo_fast:
        state.apply_demo_fast_cooldowns()
    for spec in schedules:
        title, due_at = parse_schedule_arg(spec)
        state.add_schedule_item(title, due_at)

    hub = TelemetryHub()
    if ui_only:
        llm = None
        tts = None
        stt = None
        fillers = None
        hub.set_system_info(
            llm_backend="ui-only",
            llm_model="disabled",
            stt_backend="disabled",
            tts_backend="disabled",
            robot_mode="disabled",
            sensor_mode="mock" if mock_sensors else "arduino_serial",
        )
    else:
        llm = build_llm_backend(
            backend=config.llm_backend,
            mlx_model=config.llm_model,
            openai_base_url=config.openai_base_url,
            openai_api_key=config.openai_api_key,
            openai_model=config.openai_model,
            max_tokens=config.llm_max_tokens,
            temperature=config.llm_temperature,
        )
        tts = build_tts_engine(
            backend=config.tts_backend,
            model_repo=config.tts_model,
            voice=config.tts_voice,
            ref_audio=config.tts_ref_audio,
        )
        stt = (
            None
            if text_only
            else build_stt_engine(
                backend=config.stt_backend,
                model_repo=config.stt_model,
                language=config.stt_language,
                device=config.stt_device,
                compute_type=config.stt_compute_type,
            )
        )
        fillers = FillerManager(cache_dir=config.cache_dir, tts=tts)
        hub.set_system_info(
            llm_backend=type(llm).__name__,
            llm_model=getattr(llm, "model_repo", getattr(llm, "model", "-")),
            stt_backend=type(stt).__name__ if stt else "text-mode",
            tts_backend=type(tts).__name__,
            robot_mode="desktop_fallback" if no_robot else ("reachy_app" if external_mini is not None else "reachy_mini"),
            sensor_mode="mock" if mock_sensors else "arduino_serial",
        )

    return DonaRuntime(
        config=config,
        robot=robot,
        sensors=sensors,
        weather=weather,
        state=state,
        llm=llm,
        tts=tts,
        stt=stt,
        fillers=fillers,
        hub=hub,
        text_only=text_only,
        ui_only=ui_only,
    )


class DonaReachyApp(ReachyMiniApp):
    """Official Reachy Mini Control app entry point for Dona."""

    custom_app_url: str | None = "http://127.0.0.1:8765"
    dont_start_webserver: bool = True
    request_media_backend: str | None = None

    def run(self, reachy_mini: Any, stop_event: threading.Event) -> None:
        if not logging.getLogger().handlers:
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            )

        config = DonaConfig.from_env()
        runtime = build_runtime(config, external_mini=reachy_mini)

        async def _run_until_stopped() -> None:
            async def _watch_stop() -> None:
                while not stop_event.is_set():
                    await asyncio.sleep(0.25)
                runtime.stop()

            watcher = asyncio.create_task(_watch_stop(), name="reachy_stop_watcher")
            try:
                await runtime.start()
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        asyncio.run(_run_until_stopped())


async def async_main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config = DonaConfig.from_env()
    if args.no_ui:
        config.enable_web_ui = False
    if args.no_wake_word:
        config.wake_word_enabled = False
    if args.port is not None:
        config.web_port = args.port

    runtime = build_runtime(
        config,
        no_robot=args.no_robot,
        mock_sensors=args.mock_sensors,
        text_only=args.text,
        ui_only=args.ui_only,
        demo_fast=args.demo_fast,
        schedules=args.schedule,
    )
    await runtime.start()


def main() -> None:
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
