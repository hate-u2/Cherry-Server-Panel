@echo off
title Cherry Server Panel
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python 3.9 or newer is required. Install it from https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" in the installer.
  pause
  exit /b 1
)
python -c "import psutil" >nul 2>nul || python -m pip install --quiet psutil
python panel.py
echo.
echo The panel has stopped.
pause
