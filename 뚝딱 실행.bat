@echo off
rem Start the floating widget. Run setup.ps1 once before the first start.
set "EL=%LOCALAPPDATA%\mdbf-ttukttak\runtime\node_modules\electron\dist\electron.exe"
if not exist "%EL%" (
  echo Run setup.ps1 first:  powershell -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
  pause
  exit /b 1
)
start "" "%EL%" "%~dp0."
