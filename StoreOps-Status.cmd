@echo off
call "%~dp0scripts\storeops.cmd" status
exit /b %errorlevel%
