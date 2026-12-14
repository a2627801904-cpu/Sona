@echo off
setlocal
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [LiveSub-Hub] Virtual environment not found: .venv
    echo Run one of the following in this folder:
    echo   uv sync
    echo   python -m venv .venv
    echo   .venv\Scripts\pip install -e .
    pause
    exit /b 1
)

if not exist "config.yaml" (
    copy /y "config.example.yaml" "config.yaml" >nul
    echo [LiveSub-Hub] Created config.yaml from config.example.yaml
)

echo [LiveSub-Hub] Headless mode: gateway, engines and capture, no overlay window
"%PY%" -m app.main --headless %*
if errorlevel 1 (
    echo.
    echo [LiveSub-Hub] Exit code %errorlevel% - see the logs folder
    pause
)
endlocal
