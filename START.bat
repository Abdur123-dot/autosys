@echo off
setlocal
title AutoSys
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto nosetup
if not exist "autosys.db" goto nosetup
echo Keep this window open while you use AutoSys.
echo To stop AutoSys, press Ctrl+C or close this window.
echo.
".venv\Scripts\python.exe" "windows\start.py"
pause
exit /b 0

:nosetup
echo Please run SETUP.bat first.
pause
exit /b 1
