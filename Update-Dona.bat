@echo off
setlocal
cd /d "%~dp0"

if "%~1"=="" (
    if exist ".venv\Scripts\pythonw.exe" (
        start "" ".venv\Scripts\pythonw.exe" -m dona.updater --gui
        exit /b 0
    )
)

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m dona.updater --gui %*
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Python was not found. Please run Setup-Dona.bat first.
        pause
        exit /b 1
    )
    python -m dona.updater --gui %*
)

if errorlevel 1 (
    echo.
    pause
)
