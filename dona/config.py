"""Typed configuration for Dona, loaded from environment / .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dona.audio.wakeword import DEFAULT_WAKE_WORDS

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional at unit-test time
    load_dotenv = None


def _env_str(key: str, default: str) -> str:
    val = os.environ.get(key)
    return val.strip() if val is not None and val.strip() != "" else default


def _env_float(key: str, default: float) -> float:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_int(key: str, default: int) -> int:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class DonaConfig:
    """Central runtime configuration for sensors, robot, audio, and LLM."""

    # Serial / Arduino Nano
    serial_port: str = "auto"
    serial_baud: int = 115200
    temp_offset_c: float = -4.0

    # LLM ("auto", "mlx", or "openai_compat")
    llm_backend: str = "auto"
    llm_model: str = "mlx-community/Qwen3-4B-4bit"
    openai_base_url: str = "http://127.0.0.1:11434/v1"
    openai_api_key: str = "local"
    openai_model: str = "qwen3:8b"
    llm_max_tokens: int = 90
    llm_temperature: float = 0.78
    llm_max_sentences: int = 2
    extra_instructions: str = ""

    # STT ("auto", "mlx", or "faster_whisper")
    stt_backend: str = "auto"
    stt_model: str = "mlx-community/whisper-large-v3-turbo"
    stt_language: str = "en"
    stt_device: str = "auto"
    stt_compute_type: str = "auto"

    # Wake Word Gate
    wake_word_enabled: bool = True
    wake_words: tuple[str, ...] = DEFAULT_WAKE_WORDS
    wake_conversation_window_sec: float = 0.0

    # TTS ("chatterbox", "kokoro", "auto", "woof", "kokoro_onnx", "macos_say", or "windows_sapi")
    tts_backend: str = "chatterbox"
    tts_model: str = "mlx-community/chatterbox-turbo-4bit"
    tts_voice: str = "turbo-4bit"
    tts_ref_audio: str = ""

    # Web Admin Panel
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    enable_web_ui: bool = True

    # Reachy Mini
    reachy_media_backend: str = "default"
    emotions_dataset: str = "pollen-robotics/reachy-mini-emotions-library"
    side_eye_dataset: str = ""
    expressions_config_path: str = ""
    idle_motion_enabled: bool = True
    face_tracking_enabled: bool = True
    face_tracking_hz: float = 6.0
    face_reappear_sec: float = 15.0
    face_ignored_sec: float = 300.0

    # Weather (Open-Meteo; "auto" uses free IP geolocation, lat/lon are offline fallback)
    weather_lat: float = 41.0082
    weather_lon: float = 28.9784
    weather_city: str = "auto"

    # Obsession thresholds & timers
    hydration_enabled: bool = False
    hydration_interval_min: float = 45.0
    empty_room_callout_sec: float = 60.0
    temp_low_c: float = 14.0
    temp_high_c: float = 40.0
    humidity_low: float = 20.0
    humidity_high: float = 80.0
    iaq_warn_threshold: float = 35.0
    alert_persist_sec: float = 30.0
    global_alert_cooldown_sec: float = 120.0
    sees_you_cooldown_sec: float = 7200.0
    alarm_repeat_sec: float = 18.0
    ics_folder: str = ""

    # Latency-masking fillers (wait quietly for initial delay, then repeat periodically)
    filler_initial_delay_sec: float = 4.0
    filler_repeat_interval_sec: float = 7.0
    filler_0s_delay_sec: float = 0.25
    filler_4s_delay_sec: float = 4.0
    filler_7s_delay_sec: float = 7.0

    # Paths
    project_root: Path = Path(__file__).resolve().parent.parent
    cache_dir: Path = Path(__file__).resolve().parent.parent / "cache"

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "DonaConfig":
        """Load configuration from an optional .env file and OS environment."""
        if load_dotenv is not None:
            target = env_path or (Path(__file__).resolve().parent.parent / ".env")
            if target.exists():
                load_dotenv(target)

        return cls(
            serial_port=_env_str("SERIAL_PORT", "auto"),
            serial_baud=_env_int("SERIAL_BAUD", 115200),
            temp_offset_c=_env_float("TEMP_OFFSET_C", -4.0),
            llm_backend=_env_str("LLM_BACKEND", "auto"),
            llm_model=_env_str("LLM_MODEL", "mlx-community/Qwen3-4B-4bit"),
            openai_base_url=_env_str("OPENAI_BASE_URL", "http://127.0.0.1:11434/v1"),
            openai_api_key=_env_str("OPENAI_API_KEY", "local"),
            openai_model=_env_str("OPENAI_MODEL", "qwen3:8b"),
            llm_max_tokens=_env_int("LLM_MAX_TOKENS", 90),
            llm_temperature=_env_float("LLM_TEMPERATURE", 0.78),
            llm_max_sentences=_env_int("LLM_MAX_SENTENCES", 2),
            stt_backend=_env_str("STT_BACKEND", "auto"),
            stt_model=_env_str("STT_MODEL", "mlx-community/whisper-large-v3-turbo"),
            stt_language=_env_str("STT_LANGUAGE", "en"),
            stt_device=_env_str("STT_DEVICE", "auto"),
            stt_compute_type=_env_str("STT_COMPUTE_TYPE", "auto"),
            wake_word_enabled=_env_bool("WAKE_WORD_ENABLED", True),
            wake_words=tuple(
                w.strip().lower()
                for w in _env_str("WAKE_WORDS", ",".join(DEFAULT_WAKE_WORDS)).split(",")
                if w.strip()
            ),
            wake_conversation_window_sec=_env_float("WAKE_CONVERSATION_WINDOW_SEC", 0.0),
            tts_backend=_env_str("TTS_BACKEND", "chatterbox"),
            tts_model=_env_str("TTS_MODEL", "mlx-community/chatterbox-turbo-4bit"),
            tts_voice=_env_str("TTS_VOICE", "turbo-4bit"),
            tts_ref_audio=_env_str("TTS_REF_AUDIO", ""),
            web_host=_env_str("WEB_HOST", "127.0.0.1"),
            web_port=_env_int("WEB_PORT", 8765),
            enable_web_ui=_env_bool("ENABLE_WEB_UI", True),
            reachy_media_backend=_env_str("REACHY_MEDIA_BACKEND", "default"),
            emotions_dataset=_env_str("REACHY_EMOTIONS_DATASET", "pollen-robotics/reachy-mini-emotions-library"),
            side_eye_dataset=_env_str("REACHY_SIDE_EYE_DATASET", ""),
            expressions_config_path=_env_str("EXPRESSIONS_CONFIG_PATH", ""),
            idle_motion_enabled=_env_bool("IDLE_MOTION_ENABLED", True),
            face_tracking_enabled=_env_bool("FACE_TRACKING_ENABLED", True),
            face_tracking_hz=_env_float("FACE_TRACKING_HZ", 6.0),
            face_reappear_sec=_env_float("FACE_REAPPEAR_SEC", 15.0),
            face_ignored_sec=_env_float("FACE_IGNORED_SEC", 300.0),
            weather_lat=_env_float("WEATHER_LAT", 41.0082),
            weather_lon=_env_float("WEATHER_LON", 28.9784),
            weather_city=_env_str("WEATHER_CITY", "auto"),
            hydration_enabled=_env_bool("HYDRATION_ENABLED", False),
            hydration_interval_min=_env_float("HYDRATION_INTERVAL_MIN", 45.0),
            empty_room_callout_sec=_env_float("EMPTY_ROOM_CALLOUT_SEC", 60.0),
            temp_low_c=_env_float("TEMP_LOW_C", 14.0),
            temp_high_c=_env_float("TEMP_HIGH_C", 40.0),
            humidity_low=_env_float("HUMIDITY_LOW", 20.0),
            humidity_high=_env_float("HUMIDITY_HIGH", 80.0),
            iaq_warn_threshold=_env_float("IAQ_WARN_THRESHOLD", 35.0),
            alert_persist_sec=_env_float("ALERT_PERSIST_SEC", 30.0),
            global_alert_cooldown_sec=_env_float("GLOBAL_ALERT_COOLDOWN_SEC", 120.0),
            sees_you_cooldown_sec=_env_float("SEES_YOU_COOLDOWN_SEC", 7200.0),
            alarm_repeat_sec=_env_float("ALARM_REPEAT_SEC", 18.0),
            ics_folder=_env_str("ICS_FOLDER", ""),
            filler_initial_delay_sec=_env_float("FILLER_INITIAL_DELAY_SEC", 4.0),
            filler_repeat_interval_sec=_env_float("FILLER_REPEAT_INTERVAL_SEC", 7.0),
            filler_0s_delay_sec=_env_float("FILLER_0S_DELAY_SEC", 0.25),
            filler_4s_delay_sec=_env_float("FILLER_4S_DELAY_SEC", 4.0),
            filler_7s_delay_sec=_env_float("FILLER_7S_DELAY_SEC", 7.0),
        )

    def apply_demo_fast_mode(self) -> None:
        """Shorten timers for classroom/live demos."""
        self.hydration_interval_min = 2.0
        self.empty_room_callout_sec = 15.0
        self.alert_persist_sec = 4.0
        self.global_alert_cooldown_sec = 15.0
        self.face_reappear_sec = 8.0
        self.face_ignored_sec = 45.0
