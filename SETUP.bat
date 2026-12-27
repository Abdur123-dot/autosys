@echo off
setlocal
title AutoSys
cd /d "%~dp0"
echo ============================================
echo  AutoSys setup (needs internet, 5-15 minutes)
echo ============================================
echo.
if not exist "requirements.txt" goto notextracted
py -3.11 --version >nul 2>&1
if errorlevel 1 goto nopython
py -3.11 -c "import sys,sysconfig; sys.exit(0 if sysconfig.get_platform()=='win-amd64' else 1)"
if errorlevel 1 goto wrongpython

echo [1/4] Creating the Python environment...
if exist ".venv\Scripts\python.exe" goto haveenv
py -3.11 -m venv .venv
if errorlevel 1 goto failed
:haveenv

echo [2/4] Installing the libraries. Please wait...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed

echo [3/4] Preparing the demo database...
if exist "autosys.db" goto havedb
copy /y "demo\autosys_demo.db" "autosys.db" >nul
if errorlevel 1 goto failed
:havedb

echo [4/4] Checking the system...
".venv\Scripts\python.exe" "windows\check.py"
if errorlevel 1 goto failed

echo.
echo SETUP IS COMPLETE. Now double-click START.bat
pause
exit /b 0

:notextracted
echo Please extract the whole zip file first, then run SETUP.bat again.
pause
exit /b 1

:nopython
echo Python 3.11 was not found. Install it from this address, then run SETUP.bat again:
echo https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
echo Tick "Add python.exe to PATH" on the first screen of the installer.
pause
exit /b 1

:wrongpython
echo This Python 3.11 is not the normal 64-bit version. Uninstall it and install this one:
echo https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe
pause
exit /b 1

:failed
echo.
echo SETUP DID NOT FINISH. Read the message above.
echo Check the internet connection and run SETUP.bat again.
pause
exit /b 1
