@echo off
setlocal
set "option="
if /i "%~1"=="--no-open" set "option=--no-open"
call "%~dp0cablesim.cmd" update %option%
set "rc=%errorlevel%"
if not defined CABLESIM_NO_PAUSE pause
exit /b %rc%
