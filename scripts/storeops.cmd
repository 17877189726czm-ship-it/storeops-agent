@echo off
setlocal
if "%1"=="start" echo [StoreOps] Checking services...
cd /d "%~dp0.." || exit /b 1
if not defined STOREOPS_PYTHON if exist ".venv\Scripts\python.exe" set "STOREOPS_PYTHON=%CD%\.venv\Scripts\python.exe"
if not defined STOREOPS_PYTHON if exist "D:\Miniconda3\python.exe" set "STOREOPS_PYTHON=D:\Miniconda3\python.exe"
if not defined STOREOPS_PYTHON set "STOREOPS_PYTHON=python"
if "%1"=="backup" goto backup
if "%1"=="verify" goto backup
if "%1"=="restore-copy" goto backup
"%STOREOPS_PYTHON%" scripts\storeops.py %*
goto done
:backup
"%STOREOPS_PYTHON%" scripts\store_backup.py %*
:done
set "rc=%errorlevel%"
if not "%rc%"=="0" echo See docs/development/PHASE20B.md for setup and troubleshooting.
if not defined STOREOPS_NO_PAUSE if not "%rc%"=="0" pause
if not defined STOREOPS_NO_PAUSE if "%rc%"=="0" if "%1"=="status" pause
if not defined STOREOPS_NO_PAUSE if "%rc%"=="0" if "%1"=="backup" pause
if not defined STOREOPS_NO_PAUSE if "%rc%"=="0" if "%1"=="verify" pause
if not defined STOREOPS_NO_PAUSE if "%rc%"=="0" if "%1"=="restore-copy" pause
if not defined STOREOPS_NO_PAUSE if "%rc%"=="0" if "%1"=="stop" pause
exit /b %rc%
