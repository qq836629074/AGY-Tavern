@echo off
setlocal
chcp 65001 >nul
title AGY-Tavern 本地酒馆控制台
cd /d "%~dp0"

set "PY_CMD="
set "PY_ARGS="

if exist "%~dp0runtime\python\python.exe" (
  set "PY_CMD=%~dp0runtime\python\python.exe"
  goto :ensure_vendor
)

where python >nul 2>nul
if not errorlevel 1 (
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "PY_CMD=python"
    goto :ensure_vendor
  )
)

where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 (
    set "PY_CMD=py"
    set "PY_ARGS=-3"
    goto :ensure_vendor
  )
)

if exist "%~dp0bootstrap_python.ps1" (
  echo [AGY-Tavern] 未检测到本机 Python 3.10+，正在自动准备便携版 Python 3.12.8（首次约需几十秒）...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap_python.ps1"
  if not errorlevel 1 (
    if exist "%~dp0runtime\python\python.exe" (
      set "PY_CMD=%~dp0runtime\python\python.exe"
      goto :launch
    )
  )
)

echo [错误] 需要 Python 3.10+ 运行环境，且自动拉取便携版失败。
echo [提示] 若下载超时，请暂时关闭加速器 / 全局代理或放行防火墙后重试。
echo 也可手动前往 https://www.python.org/downloads/ 安装 Python 3.10+ 后再次双击启动。
pause
exit /b 1

:ensure_vendor
if not exist "%~dp0vendor\bs4\__init__.py" (
  if exist "%~dp0bootstrap_python.ps1" (
    echo [AGY-Tavern] 正在补齐书源解析依赖组件（beautifulsoup4 / soupsieve）...
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap_python.ps1" -VendorOnly
  )
)

:launch
echo [AGY-Tavern] 正在启动本地酒馆服务，稍后将自动打开浏览器...
"%PY_CMD%" %PY_ARGS% web_ui.py --host 127.0.0.1 --port 8765 --open %*
if errorlevel 1 pause
