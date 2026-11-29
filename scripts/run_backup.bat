@echo off
rem One-shot database backup. Keeps the newest 14 copies by default.
setlocal
pushd "%~dp0.." || exit /b 1
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] venv python not found: %PY%
  popd
  exit /b 1
)
"%PY%" "scripts\backup.py" --keep 14
popd
