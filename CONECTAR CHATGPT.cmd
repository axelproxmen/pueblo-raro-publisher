@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined PUBLISHER_TENANT set "PUBLISHER_TENANT=pueblo-raro"
if not exist ".venv\Scripts\python.exe" (
  echo Ejecuta primero INSTALAR EN WINDOWS.cmd
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m publisher.connect
pause
