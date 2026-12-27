@echo off
setlocal
title AutoSys
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto nosetup
if not exist "autosys.db" goto nosetup
echo Moving the demo sales history to the end of last month and calculating the forecasts again.
echo This takes about a minute. A backup is made first.
echo.
".venv\Scripts\python.exe" -m flask --app run.py shift-history
pause
exit /b 0

:nosetup
echo Please run SETUP.bat first.
pause
exit /b 1
