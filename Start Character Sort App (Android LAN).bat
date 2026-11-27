@echo off
setlocal
cd /d "%~dp0"
title Character Sort App (Android LAN)

set "OPEN_FLAG=--open"
if /I "%~1"=="--no-open" set "OPEN_FLAG="

powershell -NoProfile -Command "try { $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/status' -TimeoutSec 1; if ($r.ok) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 (
    echo Character Sort App companion server is already running on port 8765.
    echo Note: If it was started on 127.0.0.1 only, close that window first to bind 0.0.0.0 for Android LAN.
    if defined OPEN_FLAG start "" "http://127.0.0.1:8765"
    exit /b 0
)

if not exist ".venv\Scripts\python.exe" (
    echo First-time setup: installing dependencies with uv...
    uv sync --python 3.12
    if errorlevel 1 (
        echo Setup failed. Press any key to close.
        pause
        exit /b 1
    )
)

echo Starting Character Sort App companion server for PC + Android LAN...
echo Open the printed "LAN / Android URL" on your phone's browser.
echo Close this window when you are done sorting.
".venv\Scripts\python.exe" -m organizer.cli serve --host 0.0.0.0 --port 8765 %OPEN_FLAG%
if errorlevel 1 (
    echo.
    echo Server exited with an error. Press any key to close.
    pause
    exit /b 1
)
