@echo off
rem Double-click me: installs and starts localsearch (safe to run again).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
if errorlevel 1 (
  echo.
  echo Something went wrong. The details are in install-log.txt - just tell Claude "check the log".
)
echo.
pause
