@echo off
setlocal
title AGY-Tavern Web Console
cd /d "%~dp0"

set "PY_CMD="
set "PY_ARGS="

if exist "%~dp0runtime\python\python.exe" (
  set "PY_CMD=%~dp0runtime\python\python.exe"
  goto :launch
)

where python >nul 2>nul
if not errorlevel 1 (
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "PY_CMD=python"
    goto :launch
  )
)

where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "PY_CMD=py"
    set "PY_ARGS=-3"
    goto :launch
  )
)

if exist "%~dp0bootstrap_python.ps1" (
  echo [AGY-Tavern] Python 3.10+ not found. Bootstrapping portable Python 3.12.8...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap_python.ps1"
  if not errorlevel 1 (
    if exist "%~dp0runtime\python\python.exe" (
      set "PY_CMD=%~dp0runtime\python\python.exe"
      goto :launch
    )
  )
)

echo [ERROR] Python 3.10+ is required and automatic portable bootstrap failed.
echo [TIP] If download timed out, please temporarily disable UU Accelerator / global proxy / firewall blocking and retry.
echo Please install Python 3.10+ from https://www.python.org/downloads/ and try again.
pause
exit /b 1

:launch
"%PY_CMD%" %PY_ARGS% web_ui.py --host 127.0.0.1 --port 8765 --open %*
if errorlevel 1 pause
