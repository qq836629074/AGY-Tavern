@echo off
title AGY-Tavern Web Console
cd /d "%~dp0"
python web_ui.py --host 127.0.0.1 --port 8765 --open
if errorlevel 1 pause
