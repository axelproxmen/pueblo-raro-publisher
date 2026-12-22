@echo off
setlocal
cd /d "%~dp0" || exit /b 1
git status --short
echo Solo se enviaran los commits de la rama codex/publisher-05.
git push -u origin refs/heads/codex/publisher-05:refs/heads/codex/publisher-05
if errorlevel 1 (
  echo No se pudo subir la rama. Revisa el acceso de escritura en GitHub.
  pause
  exit /b 1
)
echo Rama enviada. Revisa la ejecucion en GitHub Actions.
pause
