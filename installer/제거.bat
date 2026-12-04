@echo off
chcp 65001 >nul
title 몽당분필 뚝딱 제거
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
echo.
pause
