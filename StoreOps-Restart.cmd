@echo off
call "%~dp0scripts\storeops.cmd" restart
exit /b %errorlevel%
