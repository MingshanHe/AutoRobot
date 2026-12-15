@echo off
rem Starts AutoRobot from source. scripts\setup.ps1 installs what it needs.
set "EXE=%LOCALAPPDATA%\autorobot-dev\node_modules\electron\dist\electron.exe"
if not exist "%EXE%" (
  echo Run this once first:
  echo   powershell -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1"
  pause
  exit /b 1
)
start "" "%EXE%" "%~dp0app"
