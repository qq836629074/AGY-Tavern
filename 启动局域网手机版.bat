@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [AGY-Tavern] 正在启动局域网手机访问模式（带 6 位 PIN 口令保护，仅限自家 Wi-Fi 使用）...
where python >nul 2>nul && (python web_ui.py --lan --port 8765 --open & goto :eof)
where py >nul 2>nul && (py -3 web_ui.py --lan --port 8765 --open & goto :eof)
echo 未检测到 Python，请先运行「启动酒馆网页.bat」自动配置环境。
pause
