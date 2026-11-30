@echo off
rem Browser Agent Engine: one-click setup (venv + dependencies + frontend build)
cd /d "%~dp0"
set PYTHONUTF8=1
where py >nul 2>nul
if errorlevel 1 (
  python "scripts\setup.py" %*
) else (
  py -3 "scripts\setup.py" %*
)
if errorlevel 1 echo.&echo [FAILED] See the messages above.
pause
