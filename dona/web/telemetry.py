"""In-memory real-time telemetry, conversation, and event store for Dona Admin UI."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import platform
import threading
import time
from typing import Any, Optional

from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.sensors.iaq import IAQAssessment, SensorReading
from dona.sensors.scenarios import ScenarioManager
from dona.sensors.serial_bridge import MockSensorBridge, SensorBridge
from dona.sensors.weather import WeatherSnapshot
from dona.audio.wakeword import WakeWordGate


class TelemetryHub:
    """Thread-safe live snapshot builder for REST (/api/state) and WebSocket (/ws)."""

    def __init__(self, max_history: int = 120, max_chat: int = 50, max_events: int = 80) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.history: deque[dict[str, Any]] = deque(maxlen=max_history)
        self.conversation: deque[dict[str, Any]] = deque(maxlen=max_chat)
        self.events: deque[dict[str, Any]] = deque(maxlen=max_events)

        self.system_info: dict[str, str] = {
            "os": f"{platform.system()} ({platform.machine()})",
            "python": platform.python_version(),
            "llm_backend": "uninitialized",
            "llm_model": "-",
            "stt_backend": "-",
            "tts_backend": "-",
            "robot_mode": "-",
            "sensor_mode": "-",
        }
        self.metrics: dict[str, Any] = {
            "last_stt_ms": None,
            "last_llm_ttft_ms": None,
            "last_llm_tok_s": None,
            "last_tts_ms": None,
            "total_turns": 0,
        }
        self._last_recorded_reading_ts: float = 0.0

    def set_system_info(self, **kwargs: str) -> None:
        with self._lock:
            for k, v in kwargs.items():
                self.system_info[k] = v

    def record_sample(self, reading: Optional[SensorReading], iaq: Optional[IAQAssessment]) -> None:
        if reading is None:
            return
        with self._lock:
            # Avoid duplicating exact same reading timestamp
            if reading.timestamp <= self._last_recorded_reading_ts:
                return
            self._last_recorded_reading_ts = reading.timestamp
            self.history.append(
                {
                    "ts": round(reading.timestamp, 2),
                    "time": datetime.fromtimestamp(reading.timestamp).strftime("%H:%M:%S"),
                    "t": round(reading.temperature_c, 2),
                    "h": round(reading.humidity_pct, 2),
                    "p": round(reading.pressure_hpa, 2),
                    "gas": round(reading.gas_resistance_ohm, 1),
                    "iaq": round(iaq.iaq_score, 1) if iaq is not None else None,
                    "present": bool(reading.present),
                }
            )

    def add_chat(self, role: str, text: str, mood: str = "calm") -> None:
        with self._lock:
            self.conversation.append(
                {
                    "ts": time.time(),
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "role": role,
                    "mood": mood,
                    "text": text,
                }
            )

    def add_event(self, kind: str, message: str, level: str = "info") -> None:
        with self._lock:
            self.events.append(
                {
                    "ts": time.time(),
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "level": level,
                    "kind": kind,
                    "message": message,
                }
            )

    def update_metrics(
        self,
        *,
        stt_ms: Optional[float] = None,
        llm_ttft_ms: Optional[float] = None,
        llm_tok_s: Optional[float] = None,
        tts_ms: Optional[float] = None,
        increment_turns: bool = False,
    ) -> None:
        with self._lock:
            if stt_ms is not None:
                self.metrics["last_stt_ms"] = round(stt_ms, 1)
            if llm_ttft_ms is not None:
                self.metrics["last_llm_ttft_ms"] = round(llm_ttft_ms, 1)
            if llm_tok_s is not None:
                self.metrics["last_llm_tok_s"] = round(llm_tok_s, 1)
            if tts_ms is not None:
                self.metrics["last_tts_ms"] = round(tts_ms, 1)
            if increment_turns:
                self.metrics["total_turns"] += 1

    def build_snapshot(
        self,
        sensors: SensorBridge,
        state: DonaStateMachine,
        weather: Optional[WeatherSnapshot],
        config: DonaConfig,
        scenarios: Optional[ScenarioManager] = None,
        wake_gate: Optional[WakeWordGate] = None,
        vad: Any = None,
        robot: Any = None,
        last_stt: Optional[dict[str, Any]] = None,
        llm: Any = None,
        alarms: Any = None,
        calendar: Any = None,
        expressions: Any = None,
        face_tracker: Any = None,
    ) -> dict[str, Any]:
        real_reading, real_iaq = sensors.get_latest()
        if scenarios is not None:
            reading, iaq = scenarios.get_effective(real_reading, real_iaq)
            sim_status = scenarios.status_dict()
        else:
            reading, iaq = real_reading, real_iaq
            sim_status = {
                "active": False,
                "id": None,
                "name": None,
                "description": None,
                "notice": None,
                "elapsed_sec": 0.0,
                "duration_sec": 0.0,
                "progress_pct": 0.0,
                "available": [],
            }
        last_err = sensors.get_last_error()
        cal_info = (
            sensors.get_calibration_info()
            if not sim_status.get("active")
            else {
                "temp_offset_c": round(float(config.temp_offset_c), 2),
                "applied_offset_c": 0.0,
                "raw_temperature_c": None,
            }
        )
        now_dt = datetime.now()
        now_mono = time.monotonic()

        sensor_dict: dict[str, Any]
        if reading is not None:
            sensor_dict = {
                "connected": True,
                "is_mock": isinstance(sensors, MockSensorBridge),
                "temperature_c": round(reading.temperature_c, 2),
                "raw_temperature_c": cal_info["raw_temperature_c"],
                "applied_offset_c": cal_info["applied_offset_c"],
                "temp_offset_c": cal_info["temp_offset_c"],
                "humidity_pct": round(reading.humidity_pct, 2),
                "pressure_hpa": round(reading.pressure_hpa, 2),
                "gas_resistance_ohm": round(reading.gas_resistance_ohm, 1),
                "present": bool(reading.present),
                "age_sec": round(max(0.0, time.time() - reading.timestamp), 1),
                "last_error": last_err,
            }
        else:
            sensor_dict = {
                "connected": False,
                "is_mock": isinstance(sensors, MockSensorBridge),
                "temperature_c": None,
                "raw_temperature_c": None,
                "applied_offset_c": cal_info["applied_offset_c"],
                "temp_offset_c": cal_info["temp_offset_c"],
                "humidity_pct": None,
                "pressure_hpa": None,
                "gas_resistance_ohm": None,
                "present": sensors.get_latest_present(),
                "age_sec": None,
                "last_error": last_err,
            }

        iaq_dict: dict[str, Any]
        if iaq is not None:
            iaq_dict = {
                "iaq_score": iaq.iaq_score,
                "label": iaq.label,
                "gas_baseline_ohm": iaq.gas_baseline_ohm,
                "smoke_alert": iaq.smoke_alert,
                "is_calibrated": iaq.is_calibrated,
            }
        else:
            iaq_dict = {
                "iaq_score": None,
                "label": "waiting",
                "gas_baseline_ohm": None,
                "smoke_alert": False,
                "is_calibrated": False,
            }

        weather_dict: Optional[dict[str, Any]] = None
        if weather is not None:
            weather_dict = {
                "city": weather.city,
                "temperature_c": round(weather.temperature_c, 1),
                "apparent_temperature_c": round(weather.apparent_temperature_c, 1),
                "humidity_pct": round(weather.humidity_pct, 0),
                "precipitation_mm": round(weather.precipitation_mm, 1),
                "wind_speed_kmh": round(weather.wind_speed_kmh, 0),
                "condition": weather.condition,
            }

        schedule_list = []
        for idx, item in enumerate(state.schedule):
            due_in_min = round((item.due_at - now_dt).total_seconds() / 60.0, 1)
            schedule_list.append(
                {
                    "id": idx,
                    "title": item.title,
                    "due_at": item.due_at.strftime("%H:%M"),
                    "due_in_min": due_in_min,
                    "acknowledged": item.acknowledged,
                    "source": getattr(item, "source", "manual"),
                }
            )

        away_sec = 0.0
        if reading is not None and not reading.present:
            away_sec = max(0.0, now_mono - state.last_present_monotonic)

        with self._lock:
            vad_dict = (
                vad.status_dict()
                if vad is not None
                else {
                    "rms": 0.0,
                    "noise_floor": 0.004,
                    "threshold": 0.014,
                    "in_speech": False,
                    "speaking_muted": False,
                    "user_muted": False,
                }
            )
            audio_dict = {
                **vad_dict,
                "mic_source": robot.get_audio_source_name() if robot is not None else "unknown",
                "last_stt": dict(last_stt) if last_stt else {"text": "", "decision": "idle", "time": ""},
                "tts_backend": config.tts_backend,
                "tts_voice": config.tts_voice,
            }
            robot_dict = (
                robot.get_robot_status()
                if robot is not None
                else {
                    "connected": False,
                    "mic_source": "unknown",
                    "fallback_active": False,
                    "doa_rad": None,
                    "has_camera": False,
                    "pose": {"pitch": 0.0, "yaw": 0.0, "roll": 0.0, "left_ant": 8.0, "right_ant": 8.0},
                }
            )
            snapshot = {
                "timestamp": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "uptime_sec": round(time.time() - self.started_at, 0),
                "sensor": sensor_dict,
                "serial": sensors.get_serial_status(),
                "iaq": iaq_dict,
                "weather": weather_dict,
                "brain": {
                    "mood": state.current_mood,
                    "patience": int(getattr(state, "patience", 100)),
                    "escalation_levels": dict(state.escalation_levels),
                    "hydration_enabled": bool(config.hydration_enabled),
                    "minutes_since_hydration": round(state.minutes_since_hydration(now_mono), 1),
                    "away_sec": round(away_sec, 1),
                    "schedule": schedule_list,
                    "timers": state.get_debug_timers(now_mono),
                },
                "expression": expressions.get_status() if expressions is not None else {
                    "is_playing": False,
                    "active_category": None,
                    "active_priority": 0,
                    "active_moves": [],
                    "idle_enabled": False,
                    "is_idle_moving": False,
                    "escalation": {},
                    "last_played": None,
                },
                "face_tracking": face_tracker.get_status() if face_tracker is not None else {
                    "enabled": bool(config.face_tracking_enabled),
                    "running": False,
                    "backend_available": False,
                    "camera_available": False,
                    "face_visible": False,
                    "target_yaw_deg": 0.0,
                    "target_pitch_deg": 0.0,
                    "tracking_weight": 0.0,
                    "seconds_since_seen": None,
                },
                "thresholds": {
                    "temp_low_c": config.temp_low_c,
                    "temp_high_c": config.temp_high_c,
                    "temp_offset_c": config.temp_offset_c,
                    "humidity_low": config.humidity_low,
                    "humidity_high": config.humidity_high,
                    "iaq_warn_threshold": config.iaq_warn_threshold,
                    "hydration_enabled": bool(config.hydration_enabled),
                    "hydration_interval_min": config.hydration_interval_min,
                    "empty_room_callout_sec": config.empty_room_callout_sec,
                    "alert_persist_sec": config.alert_persist_sec,
                    "global_alert_cooldown_sec": config.global_alert_cooldown_sec,
                },
                "audio": audio_dict,
                "robot": robot_dict,
                "llm": {
                    "backend": config.llm_backend,
                    "model": config.openai_model if config.llm_backend == "openai_compat" else config.llm_model,
                    "temperature": config.llm_temperature,
                    "max_tokens": config.llm_max_tokens,
                    "max_sentences": config.llm_max_sentences,
                    "history_turns": len(getattr(llm, "history", [])) // 2 if llm is not None else 0,
                    "extra_instructions": config.extra_instructions,
                },
                "metrics": dict(self.metrics),
                "system": dict(self.system_info),
                "simulation": sim_status,
                "alarms": {
                    "items": alarms.list_active(now_dt) if alarms is not None else [],
                    "ringing": alarms.has_ringing() if alarms is not None else False,
                },
                "calendar": calendar.status_dict() if calendar is not None else {
                    "folder": "",
                    "enabled": False,
                    "files": [],
                    "files_count": 0,
                    "events_count": 0,
                    "last_sync": None,
                    "last_error": None,
                },
                "wake": wake_gate.status_dict(now_mono) if wake_gate is not None else {
                    "enabled": config.wake_word_enabled,
                    "wake_words": list(config.wake_words),
                    "awake": not config.wake_word_enabled,
                    "remaining_sec": 0.0,
                    "window_sec": config.wake_conversation_window_sec,
                },
                "history": list(self.history),
                "conversation": list(self.conversation),
                "events": list(self.events),
            }
        return snapshot
