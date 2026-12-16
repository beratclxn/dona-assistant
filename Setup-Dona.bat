@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==============================================
echo   Dona - Smart Home Assistant Windows Setup
echo ==============================================
echo.

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3.12 --version >nul 2>&1
    if !errorlevel!==0 set "PY_CMD=py -3.12"
)
if not defined PY_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 set "PY_CMD=python"
)
if not defined PY_CMD (
    where python3 >nul 2>&1
    if %errorlevel%==0 set "PY_CMD=python3"
)

if not defined PY_CMD (
    echo [ERROR] Python 3.12 was not found on PATH.
    echo Please install Python 3.12 from https://www.python.org/downloads/
    echo Make sure to check "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)

echo Using Python: %PY_CMD%
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
)

echo Installing Windows dependencies (requirements-windows.txt)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\pip.exe" install -r requirements-windows.txt
".venv\Scripts\pip.exe" install --no-deps -e .
if errorlevel 1 (
    echo [ERROR] Package installation failed.
    pause
    exit /b 1
)

echo Registering Dona inside Reachy Mini Control apps_venv...
".venv\Scripts\python.exe" -m dona.register_reachy_app
if errorlevel 1 (
    echo [NOTE] Could not register Dona in Reachy Mini Control yet.
    echo        Open Reachy Mini Control once ^(Sim or Physical^), then run Register-Reachy-App.bat.
)

".venv\Scripts\python.exe" -c "from dona.updater import ensure_windows_updater_shortcut; ensure_windows_updater_shortcut()" >nul 2>&1

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        ".venv\Scripts\python.exe" -c "from pathlib import Path; p = Path('.env'); txt = p.read_text(encoding='utf-8'); txt = txt.replace('STT_MODEL=mlx-community/whisper-large-v3-turbo', 'STT_MODEL=base.en').replace('STT_DEVICE=auto', 'STT_DEVICE=cpu').replace('STT_COMPUTE_TYPE=auto', 'STT_COMPUTE_TYPE=int8'); p.write_text(txt, encoding='utf-8')"
        echo Created .env from .env.example ^(Windows low-latency STT: base.en on cpu/int8^).
    )
)

if not exist "models" mkdir "models"

if not exist "models\voices-v1.0.bin" if not exist "voices-v1.0.bin" (
    echo Downloading Kokoro ONNX voice bank ^(voices-v1.0.bin, 27 MB^)...
    curl.exe -fL --retry 3 -o "models\voices-v1.0.bin" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
    if errorlevel 1 (
        del /f /q "models\voices-v1.0.bin" >nul 2>&1
        echo [WARNING] Could not download voices-v1.0.bin; Dona will fall back to WoofTTS.
    )
)

if not exist "models\kokoro-v1.0.onnx" if not exist "kokoro-v1.0.onnx" (
    echo Downloading Kokoro ONNX TTS model ^(kokoro-v1.0.onnx, 310 MB^)...
    curl.exe -fL --retry 3 -o "models\kokoro-v1.0.onnx" "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
    if errorlevel 1 (
        del /f /q "models\kokoro-v1.0.onnx" >nul 2>&1
        echo [WARNING] Could not download kokoro-v1.0.onnx; Dona will fall back to WoofTTS.
    )
)

if not exist "cache\underdog-woof\woof_int8.npz" (
    echo Downloading LoyalAI Underdog-Woof fallback TTS model ^(40.6 MB^)...
    ".venv\Scripts\python.exe" -c "from dona.audio.tts import WoofTTS; WoofTTS().warmup()"
    if errorlevel 1 (
        echo [WARNING] Could not pre-download Underdog-Woof; will retry on first run.
    )
)

echo Configuring persistent Ollama VRAM-saving environment variables...
setx OLLAMA_FLASH_ATTENTION 1 >nul
setx OLLAMA_KV_CACHE_TYPE q8_0 >nul
setx OLLAMA_MAX_LOADED_MODELS 1 >nul

where ollama >nul 2>&1
if %errorlevel%==0 (
    echo Ollama detected! Pulling fast local model qwen3:8b ...
    ollama pull qwen3:8b
    echo [NOTE] If Ollama was already running in your system tray, Quit and reopen it once
    echo        so OLLAMA_FLASH_ATTENTION and OLLAMA_KV_CACHE_TYPE take effect.
) else (
    echo.
    echo [NOTE] Ollama was not found on PATH.
    echo For local RTX 3060 LLM inference, install Ollama from https://ollama.com
    echo and run: ollama pull qwen3:8b
)

echo.
echo ==============================================
echo   Setup complete! Double-click Start-Dona.bat
echo ==============================================
pause
