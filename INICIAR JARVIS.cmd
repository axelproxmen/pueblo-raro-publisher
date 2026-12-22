@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined PUBLISHER_TENANT set "PUBLISHER_TENANT=pueblo-raro"
if not exist ".venv\Scripts\python.exe" (
  call "INSTALAR EN WINDOWS.cmd" || exit /b 1
)
.venv\Scripts\python.exe -m publisher.panel --jarvis
if errorlevel 1 pause
