@echo off
rem Browser Agent Engine: update to the latest version (git pull + setup)
cd /d "%~dp0"
set PYTHONUTF8=1

rem Keep the local config across upgrades (settings.json is not tracked by git)
if exist "config\settings.json" copy /y "config\settings.json" "config\settings.json.bak" >nul

git pull
if errorlevel 1 (
  rem local edits to config may block the merge: back up is taken, discard & retry
  git checkout -- config/settings.json 2>nul
  git pull
)

if not exist "config\settings.json" if exist "config\settings.json.bak" (
  copy /y "config\settings.json.bak" "config\settings.json" >nul
  echo [OK] config\settings.json restored from backup
)

call "setup.bat"
