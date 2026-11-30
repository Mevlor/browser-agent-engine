@echo off
rem Browser Agent Engine: launch the tray icon (starts the service in the background)
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "scripts\tray.py"
) else (
  start "" pythonw "scripts\tray.py"
)
