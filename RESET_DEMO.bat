@echo off
setlocal
title AutoSys
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto nosetup
if not exist "autosys.db" goto nosetup
echo This puts the original demo data back. Your present data is saved in the backups folder first.
echo.
".venv\Scripts\python.exe" -m flask --app run.py restore-db "demo\autosys_demo.db"
pause
exit /b 0

:nosetup
echo Please run SETUP.bat first.
pause
exit /b 1
