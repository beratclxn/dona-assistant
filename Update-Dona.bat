@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m dona.updater --ui %*
) else (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] Python was not found. Please run Setup-Dona.bat first.
        pause
        exit /b 1
    )
    python -m dona.updater --ui %*
)

if errorlevel 1 (
    echo.
    pause
)
