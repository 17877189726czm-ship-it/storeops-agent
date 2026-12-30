@echo off
call "%~dp0scripts\storeops.cmd" backup
exit /b %errorlevel%
