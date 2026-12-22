@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || exit /b 1
)
.venv\Scripts\python.exe -m pip install -e ".[mcp,oauth,instagram]" || exit /b 1
call "VERIFICAR EN WINDOWS.cmd" --batch
exit /b %errorlevel%
