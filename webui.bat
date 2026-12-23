@echo off
rem ============================================================
rem  comphunter Web UI - one-click launcher (Windows)
rem  Double-click this file, or run:  webui.bat [PORT]
rem  Default URL: http://127.0.0.1:8765/
rem ============================================================
setlocal
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8765"

rem Switch to this script's folder (repo root)
cd /d "%~dp0"

rem ---- Locate Python 3 (prefer the "py" launcher) ----
set "PY="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY=py"
if "%PY%"=="" (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if "%PY%"=="" (
    echo [ERROR] Python 3 is not found.
    echo         Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH", then run this file again.
    echo.
    pause
    exit /b 1
)

rem ---- UTF-8 so Chinese prices / notes display correctly ----
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

echo.
echo ============================================================
echo   comphunter Web UI
echo   URL  : http://127.0.0.1:%PORT%/
echo   Port : %PORT%
echo   Your browser will open automatically.
echo   Press Ctrl+C in this window to stop the server.
echo ============================================================
echo.

"%PY%" -X utf8 -m comphunter webui --port %PORT%
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo Server stopped. You can close this window.
) else (
    echo [ERROR] Web UI did not start (exit code %RC%).
    echo   - Is port %PORT% already in use?  Try:  webui.bat 8080
    echo   - Are you inside the repo folder with all files?
    echo     Test it with:  "%PY%" -X utf8 -m comphunter --help
    echo   - Python not working?  See:  https://www.python.org/downloads/
)
echo.
pause
endlocal
exit /b %RC%
