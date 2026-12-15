@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found.
    echo Please run Setup-Dona.bat first.
    pause
    exit /b 1
)

echo ============================================================
echo   Dona - RTX 2050 Setup for Reachy Mini Control App
echo ============================================================
echo.

echo [1/4] Writing RTX 2050 low-latency settings into .env ^(backup saved as .env.bak^)...
".venv\Scripts\python.exe" -m dona.apply_rtx2050_profile --model qwen2.5:1.5b --stt-model base.en
if errorlevel 1 (
    echo [ERROR] Failed to update .env profile.
    pause
    exit /b 1
)

echo.
echo [2/4] Setting persistent Ollama VRAM-saving environment variables...
setx OLLAMA_FLASH_ATTENTION 1 >nul
setx OLLAMA_KV_CACHE_TYPE q8_0 >nul
setx OLLAMA_MAX_LOADED_MODELS 1 >nul

echo.
echo [3/4] Checking Ollama and model qwen2.5:1.5b ...
where ollama >nul 2>&1
if %errorlevel%==0 (
    ollama list 2>nul | findstr /i "qwen2.5:1.5b" >nul 2>&1
    if errorlevel 1 (
        echo Pulling qwen2.5:1.5b ...
        ollama pull qwen2.5:1.5b
    ) else (
        echo qwen2.5:1.5b is already available in Ollama.
    )
) else (
    echo [NOTE] Ollama was not found on PATH.
    echo        Install Ollama from https://ollama.com and run: ollama pull qwen2.5:1.5b
)

echo.
echo [4/4] Re-syncing Dona into Reachy Mini Control apps_venv...
".venv\Scripts\python.exe" -m dona.register_reachy_app
if errorlevel 1 (
    echo [WARNING] Could not find Reachy Mini Control apps_venv yet.
    echo           Open Reachy Mini Control once ^(Sim or Physical^), then run Register-Reachy-App.bat.
)

echo.
echo ============================================================
echo   Done! Important next steps:
echo   1. If Ollama is already running in your system tray, Quit ^& reopen it
echo      once so it picks up FLASH_ATTENTION + KV_CACHE settings.
echo   2. Open Reachy Mini Control ^(Physical or Sim^) and click Play on "Dona".
echo ============================================================
pause
