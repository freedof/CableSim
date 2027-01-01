@echo off
setlocal
pushd "%~dp0" || exit /b 1
where docker.exe >nul 2>&1
if errorlevel 1 goto wsl
where py.exe >nul 2>&1
if errorlevel 1 goto python
py.exe -3 -I cablesim.py %1 %2
goto done
:python
python.exe -I cablesim.py %1 %2
goto done
:wsl
where wsl.exe >nul 2>&1
if errorlevel 1 goto missing
wsl.exe --cd "%CD%" --exec python3 -I cablesim.py %1 %2
goto done
:missing
echo Install Docker Desktop and Python 3.9+ or configure Docker and Python in WSL.
popd
exit /b 1
:done
set "rc=%errorlevel%"
popd
exit /b %rc%
