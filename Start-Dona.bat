@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found.
    echo Please run Setup-Dona.bat first.
    pause
    exit /b 1
)

echo ==============================================
echo   Dona - Smart Motherlike Home Assistant
echo   Admin Panel: http://127.0.0.1:8765
echo ==============================================
echo.
echo Choose launch mode:
echo   [1] Voice + Live Arduino Nano + Admin Panel (Recommended on PC)
echo   [2] Voice + Mock Sensors + Admin Panel (No Arduino needed)
echo   [3] Admin Panel Only (Instant Dashboard, no AI weights)
echo   [4] Physical Reachy Mini + Live Arduino Nano + Admin Panel
echo   [5] Reachy Mini 3D Simulation (--sim) + Live Arduino Nano + Admin Panel
echo.
set /p MODE="Enter choice [1-5] (default 2): "
if "%MODE%"=="" set "MODE=2"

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

echo.
echo Starting Dona (%ARGS%) ...
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8765"
".venv\Scripts\python.exe" -m dona.main %ARGS%

echo.
pause
