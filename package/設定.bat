@echo off
if not exist "%~dp0plugin\python\python.exe" (
  echo Please extract the zip file first.
  pause
  exit /b 1
)
"%~dp0plugin\python\python.exe" "%~dp0plugin\app\menu.py"
if errorlevel 1 pause
