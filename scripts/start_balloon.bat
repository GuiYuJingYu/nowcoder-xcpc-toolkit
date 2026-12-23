@echo off
chcp 65001 >nul
cd /d "%~dp0.."
python balloon\run_balloon.py
if errorlevel 1 pause
