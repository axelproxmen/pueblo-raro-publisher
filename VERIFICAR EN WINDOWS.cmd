@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "python=py -3"
if exist ".venv\Scripts\python.exe" set "python=.venv\Scripts\python.exe"
%python% -c "import sys; assert sys.version_info >= (3,11); import mcp, boto3, google_auth_oauthlib" || goto fail
ffmpeg -version >nul || goto fail
ffprobe -version >nul || goto fail
%python% -m pip check || goto fail
%python% -m unittest discover -s tests || goto fail
%python% -m publisher.operator check || goto fail
echo Pruebas locales completas. No se verificaron cuentas ni se publicaron videos.
if /i not "%~1"=="--batch" pause
exit /b 0
:fail
echo Verifica Python 3.11+, dependencias y FFmpeg en ACTIVACION.md.
if /i not "%~1"=="--batch" pause
exit /b 1
