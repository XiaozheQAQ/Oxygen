@echo off
setlocal
cd /d "%~dp0workspace"
set "PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
if exist "%PY%" goto run
where py >nul 2>nul
if not errorlevel 1 goto runpylauncher
python -B src\chat.py %*
exit /b %ERRORLEVEL%
:runpylauncher
py -3.10 -B src\chat.py %*
exit /b %ERRORLEVEL%
:run
"%PY%" -B src\chat.py %*
exit /b %ERRORLEVEL%
