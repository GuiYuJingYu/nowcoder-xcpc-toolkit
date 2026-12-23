@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Nowcoder XCPC Live Broadcast Server
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0server.ps1"
if errorlevel 1 pause
