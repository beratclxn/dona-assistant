"""Apply the RTX 2050 (4 GB VRAM) low-latency preset to Dona's .env file."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def resolve_fast_windows_tts(project_root: Path) -> tuple[str, str]:
    """Select Kokoro ONNX if local weights exist, else zero-latency Windows SAPI."""
    for base in (project_root, project_root / "models"):
        if (base / "kokoro-v1.0.onnx").exists() and (base / "voices-v1.0.bin").exists():
            return "kokoro_onnx", "bf_isabella"
    return "windows_sapi", "default"


def apply_rtx2050_profile(
    env_path: Path | None = None,
    *,
    model: str = "qwen2.5:1.5b",
    stt_model: str = "base.en",
    tts_backend: str | None = None,
    tts_voice: str | None = None,
    project_root: Path | None = None,
) -> dict[str, str]:
    """Idempotently update .env with RTX 2050 4 GB VRAM low-latency settings."""
    root = project_root or PROJECT_ROOT
    target = env_path or (root / ".env")
    example = root / ".env.example"

    if target.exists():
        backup = target.parent / ".env.bak"
        if not backup.exists():
            shutil.copy2(target, backup)
        raw_lines = target.read_text(encoding="utf-8").splitlines()
    elif example.exists():
        raw_lines = example.read_text(encoding="utf-8").splitlines()
    else:
        raw_lines = []

    auto_tts, auto_voice = resolve_fast_windows_tts(root)
    chosen_tts = (tts_backend or auto_tts).strip()
    chosen_voice = (tts_voice or (auto_voice if tts_backend is None else "bf_isabella")).strip()

    overrides: dict[str, str] = {
        "LLM_BACKEND": "openai_compat",
        "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
        "OPENAI_API_KEY": "local",
        "OPENAI_MODEL": model.strip() or "qwen2.5:1.5b",
        "LLM_MAX_TOKENS": "60",
        "LLM_MAX_SENTENCES": "2",
        "STT_BACKEND": "faster_whisper",
        "STT_MODEL": stt_model.strip() or "base.en",
        "STT_DEVICE": "cpu",
        "STT_COMPUTE_TYPE": "int8",
        "TTS_BACKEND": chosen_tts,
        "TTS_VOICE": chosen_voice,
        "FACE_TRACKING_ENABLED": "false",
        "IDLE_MOTION_ENABLED": "true",
    }

    seen: set[str] = set()
    updated_lines: list[str] = []
    for line in raw_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in overrides:
                updated_lines.append(f"{key}={overrides[key]}")
                seen.add(key)
                continue
        updated_lines.append(line)

    missing = [k for k in overrides if k not in seen]
    if missing:
        if updated_lines and updated_lines[-1].strip() != "":
            updated_lines.append("")
        updated_lines.append("# --- RTX 2050 Low-Latency Overrides ---")
        for key in missing:
            updated_lines.append(f"{key}={overrides[key]}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    return dict(overrides)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply Dona's RTX 2050 (4 GB VRAM) preset to .env.")
    parser.add_argument("--env-path", type=Path, default=None, help="Path to target .env file.")
    parser.add_argument("--model", type=str, default="qwen2.5:1.5b", help="Ollama model (default: qwen2.5:1.5b).")
    parser.add_argument("--stt-model", type=str, default="base.en", help="Faster-Whisper model (default: base.en).")
    args = parser.parse_args(argv)

    applied = apply_rtx2050_profile(
        env_path=args.env_path,
        model=args.model,
        stt_model=args.stt_model,
    )
    target = args.env_path or (PROJECT_ROOT / ".env")
    print(f"[OK] Applied RTX 2050 low-latency profile to {target}:")
    for k, v in applied.items():
        print(f"     {k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
