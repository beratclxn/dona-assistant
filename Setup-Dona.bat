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

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo Created .env from .env.example.
    )
)

if not exist "cache\underdog-woof\woof_int8.npz" (
    echo Downloading LoyalAI Underdog-Woof TTS model ^(40.6 MB^)...
    ".venv\Scripts\python.exe" -c "from dona.audio.tts import WoofTTS; WoofTTS().warmup()"
    if errorlevel 1 (
        echo [WARNING] Could not pre-download Underdog-Woof; will retry on first run.
    )
)

where ollama >nul 2>&1
if %errorlevel%==0 (
    echo Ollama detected! Pulling fast local model qwen3:8b ...
    ollama pull qwen3:8b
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
