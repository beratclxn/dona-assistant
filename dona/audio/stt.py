"""Cross-platform Speech-to-Text engines: MLX Whisper (macOS) & Faster-Whisper (Windows/Linux)."""

from __future__ import annotations

from abc import ABC, abstractmethod
import importlib.util
import logging
import platform
import sys
import numpy as np

from dona.mlx_worker import run_in_mlx_thread

logger = logging.getLogger(__name__)

DEFAULT_STT_INITIAL_PROMPT = "Dona, Donna."
NO_SPEECH_PROB_THRESHOLD = 0.65


class STTEngine(ABC):
    """Abstract speech-to-text interface."""

    @abstractmethod
    def warmup(self) -> None:
        """Pre-load weights."""

    @abstractmethod
    def transcribe(self, audio_16k: np.ndarray) -> str:
        """Transcribe 16 kHz mono float32 audio into text."""


class MLXWhisperSTT(STTEngine):
    """Fast local speech-to-text using mlx-whisper (Apple Silicon)."""

    def __init__(
        self,
        model_repo: str = "mlx-community/whisper-large-v3-turbo",
        language: str = "en",
        initial_prompt: str = DEFAULT_STT_INITIAL_PROMPT,
    ) -> None:
        self.model_repo = model_repo
        self.language = language
        self.initial_prompt = initial_prompt.strip()

    def _warmup_impl(self) -> None:
        silence = np.zeros(8000, dtype=np.float32)
        try:
            self._transcribe_impl(silence)
            logger.info("MLX Whisper warmed up (%s).", self.model_repo)
        except Exception as exc:
            logger.warning("MLX Whisper warmup failed: %s", exc)

    def warmup(self) -> None:
        run_in_mlx_thread(self._warmup_impl)

    def _transcribe_impl(self, audio_16k: np.ndarray) -> str:
        import mlx_whisper

        audio = np.asarray(audio_16k, dtype=np.float32)
        if len(audio) == 0:
            return ""
        kwargs: dict[str, object] = {
            "path_or_hf_repo": self.model_repo,
            "language": self.language,
            "condition_on_previous_text": False,
        }
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        result = mlx_whisper.transcribe(audio, **kwargs)

        segments = result.get("segments")
        if isinstance(segments, list) and segments:
            kept: list[str] = []
            probs: list[float] = []
            for seg in segments:
                nsp = float(seg.get("no_speech_prob", 0.0) or 0.0)
                probs.append(nsp)
                if nsp < NO_SPEECH_PROB_THRESHOLD:
                    txt = str(seg.get("text", "")).strip()
                    if txt:
                        kept.append(txt)
            if not kept:
                return ""
            text = " ".join(kept).strip()
            mean_nsp = sum(probs) / len(probs)
            if (
                self.initial_prompt
                and text.lower() == self.initial_prompt.lower()
                and mean_nsp >= 0.35
            ):
                return ""
            return text

        return str(result.get("text", "")).strip()

    def transcribe(self, audio_16k: np.ndarray) -> str:
        return run_in_mlx_thread(self._transcribe_impl, audio_16k)


class FasterWhisperSTT(STTEngine):
    """Cross-platform STT using faster-whisper (auto-selects CUDA on Windows, or CPU int8 when pinned)."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        language: str = "en",
        device: str = "auto",
        compute_type: str = "auto",
        initial_prompt: str = DEFAULT_STT_INITIAL_PROMPT,
    ) -> None:
        # Map MLX repo names to faster-whisper model names if passed via default .env
        if "/" in model_size and "mlx-community" in model_size:
            model_size = "large-v3-turbo"
        self.model_size = model_size
        self.language = language
        self.device = device.strip().lower() or "auto"
        self.compute_type = compute_type.strip().lower() or "auto"
        self.initial_prompt = initial_prompt.strip()
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        device = self.device
        if device == "auto":
            device = "cpu"
            try:
                import torch

                if torch.cuda.is_available():
                    device = "cuda"
            except Exception:
                pass

        compute_type = self.compute_type
        if compute_type == "auto":
            compute_type = "float16" if device == "cuda" else "int8"

        logger.info("Loading faster-whisper (%s on %s/%s)...", self.model_size, device, compute_type)
        self._model = WhisperModel(self.model_size, device=device, compute_type=compute_type)

    def warmup(self) -> None:
        self._ensure_loaded()
        _ = self.transcribe(np.zeros(8000, dtype=np.float32))
        logger.info("Faster-Whisper STT ready (%s).", self.model_size)

    def transcribe(self, audio_16k: np.ndarray) -> str:
        self._ensure_loaded()
        audio = np.asarray(audio_16k, dtype=np.float32)
        if len(audio) == 0:
            return ""
        kwargs: dict[str, object] = {
            "language": self.language,
            "beam_size": 1,
            "condition_on_previous_text": False,
            "without_timestamps": True,
        }
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        segments, _ = self._model.transcribe(audio, **kwargs)
        kept: list[str] = []
        probs: list[float] = []
        for seg in segments:
            nsp = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
            probs.append(nsp)
            if nsp < NO_SPEECH_PROB_THRESHOLD:
                txt = seg.text.strip()
                if txt:
                    kept.append(txt)
        if not kept:
            return ""
        text = " ".join(kept).strip()
        mean_nsp = sum(probs) / len(probs)
        if (
            self.initial_prompt
            and text.lower() == self.initial_prompt.lower()
            and mean_nsp >= 0.35
        ):
            return ""
        return text


def build_stt_engine(
    backend: str = "auto",
    model_repo: str = "mlx-community/whisper-large-v3-turbo",
    language: str = "en",
    device: str = "auto",
    compute_type: str = "auto",
) -> STTEngine:
    """Select the fastest local STT engine for the current OS/hardware."""
    selected = backend.strip().lower()
    if selected == "auto":
        is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
        if is_apple_silicon:
            selected = "mlx" if importlib.util.find_spec("mlx_whisper") is not None else "faster_whisper"
        else:
            selected = "faster_whisper"

    if selected == "mlx":
        return MLXWhisperSTT(model_repo=model_repo, language=language)
    return FasterWhisperSTT(
        model_size=model_repo,
        language=language,
        device=device,
        compute_type=compute_type,
    )
