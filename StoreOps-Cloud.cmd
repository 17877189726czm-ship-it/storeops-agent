@echo off
call "%~dp0scripts\storeops.cmd" start --cloud
exit /b %errorlevel%
