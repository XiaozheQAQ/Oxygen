@echo off
setlocal
cd /d "%~dp0workspace"
set "PY=%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
if exist "%PY%" goto run
where py >nul 2>nul
if not errorlevel 1 goto runpy
python -B src\webapp.py %*
exit /b %ERRORLEVEL%
:runpy
py -3.10 -B src\webapp.py %*
exit /b %ERRORLEVEL%
:run
"%PY%" -B src\webapp.py %*
exit /b %ERRORLEVEL%
