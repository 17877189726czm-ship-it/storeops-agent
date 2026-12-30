@echo off
call "%~dp0scripts\storeops.cmd" restore-copy
exit /b %errorlevel%
