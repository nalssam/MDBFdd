@echo off
chcp 65001 >nul
title 몽당분필 뚝딱 설치
if not exist "%~dp0install.ps1" goto :unzip
if not exist "%~dp0program\app\main.js" goto :unzip
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
exit /b 0

:unzip
echo.
echo  압축을 먼저 풀어 주세요.
echo  압축 파일을 마우스 오른쪽 단추로 누르고 [압축 풀기]를 한 다음,
echo  풀린 폴더 안의 [설치.bat]을 실행하면 됩니다.
echo.
pause
exit /b 1
