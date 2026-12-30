@echo off
call "%~dp0scripts\storeops.cmd" verify
exit /b %errorlevel%
