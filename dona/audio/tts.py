"""Cross-platform TTS engines: Chatterbox Turbo (default on Apple Silicon), Kokoro-82M, LoyalAI Underdog-Woof, macOS say, Windows SAPI."""

from __future__ import annotations

import importlib.util
import logging
import subprocess
import sys
import tempfile
import threading
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np
import soundfile as sf

from dona.mlx_worker import run_in_mlx_thread

logger = logging.getLogger(__name__)

# Dona talks slow & sweet when calm, faster when worried/anxious/mad (PDF p. 4)
MOOD_SPEED_MAP: dict[str, float] = {
    "calm": 0.88,
    "worried": 0.96,
    "anxious": 1.06,
    "scolding": 1.15,
    "smoke": 1.18,
}


CHATTERBOX_DEFAULT_MODEL = "mlx-community/chatterbox-turbo-4bit"

CHATTERBOX_VOICE_MODELS: dict[str, str] = {
    "default": "mlx-community/chatterbox-turbo-4bit",
    "turbo": "mlx-community/chatterbox-turbo-4bit",
    "turbo-4bit": "mlx-community/chatterbox-turbo-4bit",
    "turbo-fp16": "mlx-community/chatterbox-turbo-fp16",
    "standard-4bit": "mlx-community/chatterbox-4bit",
    "standard-fp16": "mlx-community/chatterbox-fp16",
}

CHATTERBOX_MOOD_TEMP_MAP: dict[str, float] = {
    "calm": 0.72,
    "worried": 0.78,
    "anxious": 0.84,
    "scolding": 0.90,
    "smoke": 0.92,
}

CHATTERBOX_MOOD_EXAGGERATION_MAP: dict[str, float] = {
    "calm": 0.35,
    "worried": 0.55,
    "anxious": 0.70,
    "scolding": 0.85,
    "smoke": 0.95,
}


def _impatience_factor(patience: int | None) -> float:
    """Convert 0-100 patience into a 0.0 (calm) .. 1.0 (exhausted) scaling factor."""
    if patience is None:
        return 0.0
    p = max(0, min(100, int(patience)))
    return (100 - p) / 100.0


def chatterbox_temperature_for_mood(mood: str, patience: int | None = None) -> float:
    base = CHATTERBOX_MOOD_TEMP_MAP.get(mood.lower(), 0.76)
    return round(min(1.05, base + 0.18 * _impatience_factor(patience)), 3)


def chatterbox_exaggeration_for_mood(mood: str, patience: int | None = None) -> float:
    base = CHATTERBOX_MOOD_EXAGGERATION_MAP.get(mood.lower(), 0.45)
    return round(min(1.0, base + 0.30 * _impatience_factor(patience)), 3)


def resolve_chatterbox_model(model_repo: str, voice: str) -> str:
    """Resolve a Chatterbox MLX Hugging Face repo from an explicit repo or voice preset."""
    if model_repo and "chatterbox" in model_repo.lower():
        return model_repo.strip()
    return CHATTERBOX_VOICE_MODELS.get(voice.strip().lower(), CHATTERBOX_DEFAULT_MODEL)


def speed_for_mood(mood: str, patience: int | None = None) -> float:
    base = MOOD_SPEED_MAP.get(mood.lower(), 0.92)
    return round(min(1.25, base + 0.10 * _impatience_factor(patience)), 3)


def _kokoro_lang_code(voice: str) -> str:
    """Select British ('b') for bf_/bm_ Kokoro voices, else American ('a')."""
    v = voice.strip().lower()
    return "b" if v.startswith(("bf_", "bm_")) else "a"


class TTSEngine(ABC):
    """Abstract Text-to-Speech interface returning 1D float32 audio + sample rate."""

    @abstractmethod
    def warmup(self) -> None:
        """Pre-load TTS weights if applicable."""

    @abstractmethod
    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        """Synthesize text into (float32 mono waveform, sample_rate)."""


class WoofTTS(TTSEngine):
    """Lightweight CPU/numpy-only LoyalAI Underdog-Woof TTS (macOS & Windows)."""

    VALID_VOICES = ("juno", "mira")

    def __init__(
        self,
        model_repo: str = "LoyalAI/Underdog-Woof",
        voice: str = "juno",
        cache_dir: Path | None = None,
        seed: int | None = 0,
    ) -> None:
        self.model_repo = model_repo
        clean_voice = voice.strip().lower()
        self.voice = clean_voice if clean_voice in self.VALID_VOICES else "juno"
        self.seed = seed
        project_root = Path(__file__).resolve().parent.parent.parent
        base_cache = cache_dir or (project_root / "cache")
        self.model_dir = base_cache / "underdog-woof"
        self._woof = None
        self._lock = threading.Lock()

    def _ensure_loaded(self) -> None:
        if self._woof is not None:
            return

        weights_path = self.model_dir / "woof_int8.npz"
        pkg_init = self.model_dir / "underdog_woof" / "__init__.py"
        if not weights_path.exists() or not pkg_init.exists():
            from huggingface_hub import snapshot_download

            logger.info("Downloading LoyalAI Underdog-Woof (%s)...", self.model_repo)
            self.model_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=self.model_repo,
                local_dir=str(self.model_dir),
                allow_patterns=["underdog_woof/*", "woof_int8.npz", "LICENSE", "NOTICE"],
            )

        dir_str = str(self.model_dir)
        if dir_str not in sys.path:
            sys.path.insert(0, dir_str)

        from underdog_woof import Woof  # type: ignore

        logger.info("Loading Underdog-Woof TTS (voice=%s)...", self.voice)
        self._woof = Woof(weights=str(weights_path), voice=self.voice)

    def warmup(self) -> None:
        self._ensure_loaded()
        _ = self.synthesize("Hello honey.", mood="calm")
        logger.info("Underdog-Woof TTS ready (voice=%s).", self.voice)

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:  # noqa: ARG002
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000

        with self._lock:
            self._ensure_loaded()
            assert self._woof is not None
            audio = self._woof(clean, seed=self.seed)
            return np.asarray(audio, dtype=np.float32).reshape(-1), int(getattr(self._woof, "sr", 24000))


class ChatterboxMLXTTS(TTSEngine):
    """Apple Silicon Chatterbox / Chatterbox Turbo TTS via mlx-audio."""

    def __init__(
        self,
        model_repo: str = CHATTERBOX_DEFAULT_MODEL,
        voice: str = "turbo-4bit",
        ref_audio: str | Path | None = None,
    ) -> None:
        self.model_repo = model_repo.strip() or CHATTERBOX_DEFAULT_MODEL
        self.voice = (voice or "turbo-4bit").strip() or "turbo-4bit"
        ref = str(ref_audio).strip() if ref_audio is not None else ""
        if not ref and Path(self.voice).is_file():
            ref = self.voice
        self.ref_audio: str | None = ref or None
        self._model = None
        self._conditionals_prepared = False

    def _is_turbo(self) -> bool:
        if "turbo" in self.model_repo.lower():
            return True
        return self._model is not None and "turbo" in type(self._model).__name__.lower()

    def _ensure_loaded_on_mlx_thread(self) -> None:
        if self._model is None:
            from mlx_audio.tts.utils import load_model

            logger.info("Loading Chatterbox MLX model (%s)...", self.model_repo)
            self._model = load_model(self.model_repo)

        if self.ref_audio and not self._conditionals_prepared:
            if Path(self.ref_audio).is_file() and hasattr(self._model, "prepare_conditionals"):
                logger.info("Preparing Chatterbox reference voice conditionals from %s...", self.ref_audio)
                self._model.prepare_conditionals(self.ref_audio)
            else:
                logger.warning(
                    "Chatterbox ref_audio '%s' not found (or unsupported); using built-in conditionals.",
                    self.ref_audio,
                )
            self._conditionals_prepared = True

    def _ensure_loaded(self) -> None:
        run_in_mlx_thread(self._ensure_loaded_on_mlx_thread)

    def _warmup_impl(self) -> None:
        self._ensure_loaded_on_mlx_thread()
        _ = self._synthesize_impl("Hello honey.", mood="calm")
        logger.info("Chatterbox MLX TTS ready (model=%s, voice=%s).", self.model_repo, self.voice)

    def warmup(self) -> None:
        run_in_mlx_thread(self._warmup_impl)

    def _synthesize_impl(
        self,
        text: str,
        mood: str = "calm",
        patience: int | None = None,
    ) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000

        self._ensure_loaded_on_mlx_thread()
        assert self._model is not None
        gen_kwargs: dict[str, object] = {
            "temperature": chatterbox_temperature_for_mood(mood, patience),
        }
        if not self._is_turbo():
            gen_kwargs["exaggeration"] = chatterbox_exaggeration_for_mood(mood, patience)
            gen_kwargs["cfg_weight"] = 0.5
            gen_kwargs["lang_code"] = "en"

        chunks: list[np.ndarray] = []
        sample_rate = int(getattr(self._model, "sample_rate", 24000) or 24000)

        for result in self._model.generate(clean, **gen_kwargs):
            audio = np.array(result.audio, dtype=np.float32, copy=True).reshape(-1)
            if len(audio) > 0:
                chunks.append(audio)
            if getattr(result, "sample_rate", None):
                sample_rate = int(result.sample_rate)

        if not chunks:
            return np.empty(0, dtype=np.float32), sample_rate
        return np.concatenate(chunks), sample_rate

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        return run_in_mlx_thread(self._synthesize_impl, text, mood, patience)


class KokoroMLXTTS(TTSEngine):
    """High-speed Apple Silicon Kokoro-82M TTS via mlx-audio."""

    def __init__(
        self,
        model_repo: str = "mlx-community/Kokoro-82M-bf16",
        voice: str = "bf_isabella",
    ) -> None:
        self.model_repo = model_repo
        self.voice = voice
        self._model = None

    def _ensure_loaded_on_mlx_thread(self) -> None:
        if self._model is None:
            from mlx_audio.tts.utils import load_model

            logger.info("Loading Kokoro MLX model (%s)...", self.model_repo)
            self._model = load_model(self.model_repo)

    def _ensure_loaded(self) -> None:
        run_in_mlx_thread(self._ensure_loaded_on_mlx_thread)

    def _warmup_impl(self) -> None:
        self._ensure_loaded_on_mlx_thread()
        _ = self._synthesize_impl("Hello honey.", mood="calm")
        logger.info("Kokoro MLX TTS ready (voice=%s).", self.voice)

    def warmup(self) -> None:
        run_in_mlx_thread(self._warmup_impl)

    def _synthesize_impl(
        self,
        text: str,
        mood: str = "calm",
        patience: int | None = None,
    ) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000

        self._ensure_loaded_on_mlx_thread()
        speed = speed_for_mood(mood, patience)
        lang_code = _kokoro_lang_code(self.voice)
        chunks: list[np.ndarray] = []
        sample_rate = 24000

        for result in self._model.generate(clean, voice=self.voice, speed=speed, lang_code=lang_code):
            audio = np.array(result.audio, dtype=np.float32, copy=True).reshape(-1)
            if len(audio) > 0:
                chunks.append(audio)
            if getattr(result, "sample_rate", None):
                sample_rate = int(result.sample_rate)

        if not chunks:
            return np.empty(0, dtype=np.float32), sample_rate
        return np.concatenate(chunks), sample_rate

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        return run_in_mlx_thread(self._synthesize_impl, text, mood, patience)


def _resolve_kokoro_onnx_paths(
    model_name: str = "kokoro-v1.0.onnx",
    voices_name: str = "voices-v1.0.bin",
) -> tuple[Path, Path]:
    """Locate Kokoro ONNX files in CWD or the project root."""
    project_root = Path(__file__).resolve().parent.parent.parent
    for base in (Path.cwd(), project_root, project_root / "models"):
        m = base / model_name
        v = base / voices_name
        if m.exists() and v.exists():
            return m, v
    return project_root / model_name, project_root / voices_name


class KokoroOnnxTTS(TTSEngine):
    """Cross-platform Kokoro-82M ONNX TTS (Windows / Linux)."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        voices_path: str | Path | None = None,
        voice: str = "bf_isabella",
    ) -> None:
        default_model, default_voices = _resolve_kokoro_onnx_paths()
        self.model_path = str(model_path or default_model)
        self.voices_path = str(voices_path or default_voices)
        self.voice = voice
        self._kokoro = None

    def _ensure_loaded(self) -> None:
        if self._kokoro is None:
            from kokoro_onnx import Kokoro

            logger.info("Loading Kokoro ONNX (%s)...", self.model_path)
            self._kokoro = Kokoro(self.model_path, self.voices_path)

    def warmup(self) -> None:
        self._ensure_loaded()
        _ = self.synthesize("Hello honey.", mood="calm")
        logger.info("Kokoro ONNX TTS ready (voice=%s).", self.voice)

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000
        self._ensure_loaded()
        onnx_lang = "en-gb" if _kokoro_lang_code(self.voice) == "b" else "en-us"
        samples, sr = self._kokoro.create(clean, voice=self.voice, speed=speed_for_mood(mood, patience), lang=onnx_lang)
        return np.asarray(samples, dtype=np.float32).reshape(-1), int(sr)


class MacOSSayTTS(TTSEngine):
    """Zero-download macOS built-in `say` TTS fallback."""

    def __init__(self, voice: str = "Samantha") -> None:
        self.voice = voice

    def warmup(self) -> None:
        logger.info("Using macOS built-in `say` TTS (voice=%s).", self.voice)

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000

        wpm = int(175 * speed_for_mood(mood, patience))
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            subprocess.run(
                [
                    "say",
                    "-v",
                    self.voice,
                    "-r",
                    str(wpm),
                    "-o",
                    str(tmp_path),
                    "--data-format=LEF32@24000",
                    clean,
                ],
                check=True,
                capture_output=True,
            )
            audio, sr = sf.read(str(tmp_path), dtype="float32")
            return np.asarray(audio, dtype=np.float32).reshape(-1), int(sr)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


class WindowsSAPITTS(TTSEngine):
    """Zero-download Windows SAPI TTS fallback via PowerShell SpeechSynthesizer."""

    def __init__(self, rate_offset: int = 0) -> None:
        self.rate_offset = rate_offset

    def warmup(self) -> None:
        logger.info("Using Windows built-in SAPI SpeechSynthesizer TTS.")

    def synthesize(self, text: str, mood: str = "calm", patience: int | None = None) -> tuple[np.ndarray, int]:
        clean = text.strip()
        if not clean:
            return np.empty(0, dtype=np.float32), 24000

        speed = speed_for_mood(mood, patience)
        sapi_rate = max(-10, min(10, int(round((speed - 1.0) * 10)) + self.rate_offset))
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        safe_text = clean.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Female); "
            f"$s.Rate = {sapi_rate}; "
            f"$s.SetOutputToWaveFile('{str(tmp_path)}'); "
            f"$s.Speak('{safe_text}'); "
            "$s.Dispose();"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                check=True,
                capture_output=True,
            )
            audio, sr = sf.read(str(tmp_path), dtype="float32")
            arr = np.asarray(audio, dtype=np.float32)
            if arr.ndim > 1:
                arr = arr.mean(axis=-1)
            return arr.reshape(-1), int(sr)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def build_tts_engine(backend: str, model_repo: str, voice: str, ref_audio: str = "") -> TTSEngine:
    """Create the requested TTS engine (defaults to Chatterbox Turbo on Apple Silicon, with cross-platform fallbacks)."""
    import platform

    selected = backend.strip().lower()
    if selected == "woof":
        repo = model_repo if "woof" in model_repo.lower() else "LoyalAI/Underdog-Woof"
        return WoofTTS(model_repo=repo, voice=voice)
    if selected == "macos_say":
        return MacOSSayTTS()
    if selected == "windows_sapi":
        return WindowsSAPITTS()
    if selected == "kokoro_onnx":
        try:
            import kokoro_onnx  # noqa: F401

            return KokoroOnnxTTS(voice=voice)
        except ImportError:
            logger.warning("kokoro-onnx not installed; falling back to Windows SAPI / macOS say.")
            return WindowsSAPITTS() if sys.platform == "win32" else MacOSSayTTS()

    is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
    has_mlx_audio = importlib.util.find_spec("mlx_audio") is not None

    if selected in ("chatterbox", "chatterbox_turbo", "chatterbox_mlx"):
        if is_apple_silicon and has_mlx_audio:
            resolved_repo = resolve_chatterbox_model(model_repo, voice)
            return ChatterboxMLXTTS(
                model_repo=resolved_repo,
                voice=voice or "turbo-4bit",
                ref_audio=ref_audio or None,
            )
        logger.warning("Chatterbox MLX requires Apple Silicon and mlx-audio; falling back to Kokoro ONNX / Underdog-Woof.")
    elif is_apple_silicon:
        if has_mlx_audio:
            if selected == "auto" and "kokoro" not in model_repo.lower() and (
                "chatterbox" in model_repo.lower() or not model_repo.strip()
            ):
                resolved_repo = resolve_chatterbox_model(model_repo, voice)
                return ChatterboxMLXTTS(
                    model_repo=resolved_repo,
                    voice=voice or "turbo-4bit",
                    ref_audio=ref_audio or None,
                )
            kokoro_repo = model_repo if "kokoro" in model_repo.lower() else "mlx-community/Kokoro-82M-bf16"
            return KokoroMLXTTS(model_repo=kokoro_repo, voice=voice)
        logger.warning("mlx-audio not installed; falling back to Underdog-Woof TTS.")
        return WoofTTS()

    m_path, v_path = _resolve_kokoro_onnx_paths()
    if m_path.exists() and v_path.exists():
        try:
            import kokoro_onnx  # noqa: F401

            return KokoroOnnxTTS(model_path=m_path, voices_path=v_path, voice=voice)
        except ImportError:
            pass

    return WoofTTS()
