@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined STOREOPS_PYTHON if exist ".venv\Scripts\python.exe" set "STOREOPS_PYTHON=%CD%\.venv\Scripts\python.exe"
if not defined STOREOPS_PYTHON if exist "D:\Miniconda3\python.exe" set "STOREOPS_PYTHON=D:\Miniconda3\python.exe"
if not defined STOREOPS_PYTHON set "STOREOPS_PYTHON=python"
echo [StoreOps] Starting simulated sales and inventory. Keep this window open.
"%STOREOPS_PYTHON%" scripts\start_demo.py
if errorlevel 1 pause
