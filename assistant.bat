@echo off
setlocal
call "%~dp0cablesim.cmd" assistant
set "rc=%errorlevel%"
if not defined CABLESIM_NO_PAUSE pause
exit /b %rc%
