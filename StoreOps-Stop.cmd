@echo off
call "%~dp0scripts\storeops.cmd" stop
exit /b %errorlevel%
