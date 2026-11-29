@echo off
rem Register two scheduled tasks:
rem   BrowserAgentEngine - start the engine under watchdog at user logon
rem   BrowserAgentBackup - daily database backup at 03:00
rem
rem Run this file as Administrator (right click -> Run as administrator).
setlocal
pushd "%~dp0.." || exit /b 1
set "ROOT=%CD%"
set "PYW=%ROOT%\.venv\Scripts\pythonw.exe"

if not exist "%PYW%" (
  echo [FAIL] venv pythonw not found: %PYW%
  popd
  exit /b 1
)

echo Registering BrowserAgentEngine ...
schtasks /Create /TN "BrowserAgentEngine" /TR "\"%PYW%\" \"%ROOT%\scripts\watchdog.py\"" /SC ONLOGON /RL HIGHEST /F
if errorlevel 1 goto fail

echo Registering BrowserAgentBackup ...
schtasks /Create /TN "BrowserAgentBackup" /TR "\"%PYW%\" \"%ROOT%\scripts\backup.py\" --keep 14" /SC DAILY /ST 03:00 /RL HIGHEST /F
if errorlevel 1 goto fail

echo.
echo [OK] Scheduled tasks created.
echo   BrowserAgentEngine : starts at logon (watchdog restarts on crash/degraded)
echo   BrowserAgentBackup : daily at 03:00
echo.
echo To remove them, run scripts\uninstall_autostart.bat as Administrator.
popd
pause
exit /b 0

:fail
echo.
echo [FAIL] schtasks failed. Please run this file as Administrator.
popd
pause
exit /b 1
