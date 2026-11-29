@echo off
rem Start the engine under the watchdog (foreground). Close this window to stop both.
setlocal
pushd "%~dp0.." || exit /b 1
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] venv python not found: %PY%
  popd
  exit /b 1
)
if not exist "logs" mkdir "logs"
set "PORT_ARG="
if not "%BA_PORT%"=="" set "PORT_ARG=--port %BA_PORT%"
echo Starting watchdog on port %BA_PORT% (empty = config default) ...
"%PY%" "scripts\watchdog.py" %PORT_ARG%
popd
