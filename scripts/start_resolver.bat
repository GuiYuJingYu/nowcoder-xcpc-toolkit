@echo off
chcp 65001 >nul
cd /d "%~dp0.."
python resolver\run_resolver.py
if errorlevel 1 pause
