@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Register Dona inside Reachy Mini Control (Apps)
echo ==================================================
echo.

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else (
    where py >nul 2>&1
    if !errorlevel!==0 (
        py -3.12 --version >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=py -3.12"
    )
    if not defined PY_CMD (
        where python >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [ERROR] Python was not found. Run Setup-Dona.bat first.
    pause
    exit /b 1
)

echo Tip: Keep Reachy Mini Control open in Simulation or Physical mode
echo      if detection fails, so Dona can locate its active daemon folder.
echo.

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m dona.register_reachy_app
) else (
    %PY_CMD% -m dona.register_reachy_app
)
if errorlevel 1 (
    echo.
    echo [WARN] Registration did not complete automatically.
    echo        Start Reachy Mini Control once ^(install any small app if Apps
    echo        is empty^) and double-click Register-Reachy-App.bat again.
) else (
    echo.
    echo ==================================================
    echo   Done! Restart Reachy Mini Control and open
    echo   the Apps tab - 'dona' will appear in the list.
    echo ==================================================
)
echo.
pause
