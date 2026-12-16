@echo off
chcp 65001 >nul
setlocal
title AGY-Tavern 局域网手机版
cd /d "%~dp0"
echo [AGY-Tavern] 正在启动局域网手机访问模式（带 6 位 PIN 口令保护，仅限自家 Wi-Fi 使用）...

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
  echo [AGY-Tavern] 未检测到 Python 3.10+，正在自动下载绿色便携版 Python 3.12.8...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap_python.ps1"
  if not errorlevel 1 (
    if exist "%~dp0runtime\python\python.exe" (
      set "PY_CMD=%~dp0runtime\python\python.exe"
      goto :launch
    )
  )
)

echo [ERROR] 需要 Python 3.10+ 才能运行，且自动拉取便携环境失败。
echo 请先运行「启动酒馆网页.bat」或手动安装 Python 3.10+ 后重试。
pause
exit /b 1

:launch
"%PY_CMD%" %PY_ARGS% web_ui.py --lan --port 8765 --open
if errorlevel 1 pause
