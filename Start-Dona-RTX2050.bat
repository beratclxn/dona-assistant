@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found.
    echo Please run Setup-Dona.bat first.
    pause
    exit /b 1
)

REM --- RTX 2050 (4 GB VRAM) Low-Latency Preset (overrides .env without editing it) ---
set "LLM_BACKEND=openai_compat"
set "OPENAI_BASE_URL=http://127.0.0.1:11434/v1"
set "OPENAI_API_KEY=local"
if not defined OPENAI_MODEL set "OPENAI_MODEL=qwen2.5:1.5b"
set "LLM_MAX_TOKENS=60"
set "LLM_MAX_SENTENCES=2"
set "OLLAMA_FLASH_ATTENTION=1"
set "OLLAMA_KV_CACHE_TYPE=q8_0"
set "OLLAMA_MAX_LOADED_MODELS=1"

REM Pin small Whisper to CPU int8 so 0 MB VRAM is used for STT
set "STT_BACKEND=faster_whisper"
set "STT_MODEL=base.en"
set "STT_DEVICE=cpu"
set "STT_COMPUTE_TYPE=int8"

REM Prefer fast Kokoro ONNX if local weights exist, else instant Windows SAPI (avoids CPU Woof stalls)
if exist "kokoro-v1.0.onnx" if exist "voices-v1.0.bin" (
    set "TTS_BACKEND=kokoro_onnx"
    set "TTS_VOICE=bf_isabella"
    goto :tts_ready
)
if exist "models\kokoro-v1.0.onnx" if exist "models\voices-v1.0.bin" (
    set "TTS_BACKEND=kokoro_onnx"
    set "TTS_VOICE=bf_isabella"
    goto :tts_ready
)
set "TTS_BACKEND=windows_sapi"
set "TTS_VOICE=default"
:tts_ready

REM Keep CPU/VRAM free by starting with face tracking paused (can be toggled ON in Admin Panel)
set "FACE_TRACKING_ENABLED=false"
set "IDLE_MOTION_ENABLED=true"

echo ============================================================
echo   Dona - RTX 2050 ^(4 GB VRAM^) Low-Latency Windows Launcher
echo   LLM : %OPENAI_MODEL% via Ollama ^(~1.1 GB VRAM^)
echo   STT : faster-whisper %STT_MODEL% ^(%STT_DEVICE%/%STT_COMPUTE_TYPE%, 0 MB VRAM^)
echo   TTS : %TTS_BACKEND% ^(%TTS_VOICE%^)
echo   UI  : http://127.0.0.1:8765
echo ============================================================
echo.

where ollama >nul 2>&1
if %errorlevel%==0 (
    ollama list 2>nul | findstr /i "%OPENAI_MODEL%" >nul 2>&1
    if errorlevel 1 (
        echo Pulling %OPENAI_MODEL% for fast RTX 2050 inference...
        ollama pull %OPENAI_MODEL%
        if errorlevel 1 (
            echo [WARNING] Could not pull %OPENAI_MODEL%. Ensure Ollama is running.
        )
    )
) else (
    echo [NOTE] Ollama was not found on PATH.
    echo        Install Ollama from https://ollama.com and run: ollama pull %OPENAI_MODEL%
    echo.
)

echo Choose launch mode:
echo   [1] Voice + Live Arduino Nano + Admin Panel ^(Recommended on PC^)
echo   [2] Voice + Mock Sensors + Admin Panel ^(No Arduino needed^)
echo   [3] Admin Panel Only ^(Instant Dashboard, no AI weights^)
echo   [4] Reachy Mini Control ^(Physical or Sim^) + Live Arduino + Admin Panel
echo   [5] Reachy Mini 3D Simulation ^(--sim^) + Live Arduino Nano + Admin Panel
echo   [6] Reachy Mini 3D Simulation ^(--sim^) + Mock Sensors + Admin Panel
echo   [7] Configure .env + Reachy Mini Control App for RTX 2050 ^(then click Play in Reachy App^)
echo.
set /p MODE="Enter choice [1-7] (default 2): "
if "%MODE%"=="" set "MODE=2"

if "%MODE%"=="7" (
    call "%~dp0Setup-RTX2050-ReachyApp.bat"
    exit /b %errorlevel%
)

set "ARGS=--no-robot --mock-sensors"
if "%MODE%"=="1" set "ARGS=--no-robot"
if "%MODE%"=="2" set "ARGS=--no-robot --mock-sensors"
if "%MODE%"=="3" set "ARGS=--ui-only --mock-sensors"
if "%MODE%"=="4" set "ARGS="
if "%MODE%"=="5" (
    echo Launching Reachy Mini 3D simulation daemon in background...
    start "Reachy Mini Sim" ".venv\Scripts\python.exe" -m reachy_mini.daemon.app.main --sim
    timeout /t 4 /nobreak >nul
    set "ARGS="
)
if "%MODE%"=="6" (
    echo Launching Reachy Mini 3D simulation daemon in background...
    start "Reachy Mini Sim" ".venv\Scripts\python.exe" -m reachy_mini.daemon.app.main --sim
    timeout /t 4 /nobreak >nul
    set "ARGS=--mock-sensors"
)

echo.
echo Starting Dona RTX 2050 Low-Latency Mode ^(%ARGS%^) ...
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8765"
".venv\Scripts\python.exe" -m dona.main %ARGS%

echo.
pause
