@echo off
rem Remove the scheduled tasks created by install_autostart.bat
setlocal
schtasks /Delete /TN "BrowserAgentEngine" /F
schtasks /Delete /TN "BrowserAgentBackup" /F
echo.
echo [OK] Scheduled tasks removed (if they existed).
pause
