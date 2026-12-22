@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined PUBLISHER_TENANT set "PUBLISHER_TENANT=pueblo-raro"
echo En OpenAI Platform usa una clave restringida con Tunnels Read y Use.
echo https://platform.openai.com/api-keys
echo No pegues la clave en ChatGPT. Ingresala solo en la solicitud oculta.
.venv\Scripts\python.exe -m publisher.connect --setup
pause
