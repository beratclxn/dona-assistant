"""Pre-generated latency-masking audio fillers (0s, 4s, 7s, error) from Dona design."""

from __future__ import annotations

import logging
import random
from pathlib import Path

import soundfile as sf

from dona.audio.tts import TTSEngine

logger = logging.getLogger(__name__)

FILLER_SCRIPTS: dict[str, list[tuple[str, str]]] = {
    "0s": [
        ("0s_1", "Oh, let me see, honey..."),
        ("0s_2", "Hmm, just a moment, sweetheart..."),
        ("0s_3", "Let Mama think for a second, dear..."),
    ],
    "4s": [
        ("4s_1", "Hold on now, let me check that properly for you, darling..."),
        ("4s_2", "You want Mama to look into that? Give me just one second, honey..."),
    ],
    "7s": [
        ("7s_1", "Oh, this old head... Give me a second, sweetheart."),
        ("7s_2", "My poor old memory is warming up, dear, bear with me..."),
    ],
    "error": [
        ("err_1", "Oh goodness, my mind just slipped! Did you check the weather outside, honey?"),
        ("err_2", "Never mind that, sweetheart — tell me, are you wearing warm socks?"),
        ("err_3", "Oh dear, I lost my train of thought! Did you open a window today?"),
    ],
    "stt_failure": [
        ("stt_fail_1", "Sorry honey, I didn't catch that, you know my ears aren't what they used to be."),
        ("stt_fail_2", "Come again, sweetheart? My old ears missed that one."),
    ],
    "wake": [
        ("wake_1", "Yes, honey? Dona is right here, listening!"),
        ("wake_2", "I'm right here, sweetheart! What do you need from Dona?"),
    ],
}


class FillerManager:
    """Pre-generates and caches Dona's filler .wav files for 0-ms latency playback."""

    def __init__(self, cache_dir: Path, tts: TTSEngine) -> None:
        self.filler_dir = cache_dir / "fillers"
        self.tts = tts
        self._files: dict[str, list[Path]] = {tier: [] for tier in FILLER_SCRIPTS}

    def _tts_signature(self) -> str:
        cls_name = type(self.tts).__name__
        voice = str(getattr(self.tts, "voice", "default")).strip().lower()
        sig = f"{cls_name}:{voice}"
        ref = getattr(self.tts, "ref_audio", None)
        if ref:
            sig = f"{sig}:{Path(str(ref)).name.lower()}"
        return sig

    def prepare(self) -> None:
        """Synthesize any missing filler clips once and store under cache/fillers/."""
        self.filler_dir.mkdir(parents=True, exist_ok=True)
        sig_path = self.filler_dir / ".tts_signature"
        current_sig = self._tts_signature()
        prev_sig = sig_path.read_text(encoding="utf-8").strip() if sig_path.exists() else ""
        force_regen = prev_sig != current_sig
        if force_regen and prev_sig:
            logger.info("TTS voice/backend changed (%s -> %s); regenerating filler cache...", prev_sig, current_sig)

        for tier, entries in FILLER_SCRIPTS.items():
            paths: list[Path] = []
            for clip_id, text in entries:
                wav_path = self.filler_dir / f"{clip_id}.wav"
                if force_regen or not wav_path.exists():
                    try:
                        audio, sr = self.tts.synthesize(text, mood="calm")
                        if len(audio) > 0:
                            sf.write(str(wav_path), audio, sr)
                    except Exception as exc:
                        logger.warning("Failed generating filler %s: %s", clip_id, exc)
                if wav_path.exists():
                    paths.append(wav_path)
            self._files[tier] = paths

        try:
            sig_path.write_text(current_sig, encoding="utf-8")
        except Exception:
            pass
        logger.info(
            "Pre-generated filler cache ready (%s) [%s].",
            ", ".join(f"{k}:{len(v)}" for k, v in self._files.items()),
            current_sig,
        )

    def get_random_wav(self, tier: str, *, exclude: Path | None = None) -> Path | None:
        choices = self._files.get(tier, [])
        if not choices:
            return None
        if exclude is not None and len(choices) > 1:
            filtered = [p for p in choices if p != exclude]
            if filtered:
                choices = filtered
        return random.choice(choices)
