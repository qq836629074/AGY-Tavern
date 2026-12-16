@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

if not exist "%APP_DIR%\launch_web.bat" (
  echo [ERROR] 未在当前目录找到 launch_web.bat，请将本脚本留在 AGY-Tavern 根目录后重试。
  pause
  exit /b 1
)

echo [AGY-Tavern] 正在桌面创建「AGY-Tavern」带图标快捷方式...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ws = New-Object -ComObject WScript.Shell; $desktop = [Environment]::GetFolderPath('Desktop'); $lnkPath = Join-Path $desktop 'AGY-Tavern.lnk'; $sc = $ws.CreateShortcut($lnkPath); $sc.TargetPath = Join-Path $env:APP_DIR 'launch_web.bat'; $sc.WorkingDirectory = $env:APP_DIR; $ico = Join-Path $env:APP_DIR 'agy_tavern.ico'; if (Test-Path $ico) { $sc.IconLocation = ($ico + ',0') }; $sc.Description = 'AGY-Tavern 本机酒馆控制台'; $sc.Save(); Write-Host ('[OK] 已创建桌面快捷方式：' + $lnkPath)"

if errorlevel 1 (
  echo [ERROR] 创建桌面快捷方式失败，请检查杀毒软件拦截或手动为 launch_web.bat 创建快捷方式。
  pause
  exit /b 1
)

echo.
echo 下次直接双击桌面上的「AGY-Tavern」图标即可一键启动酒馆！
pause
