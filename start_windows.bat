@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
%PY% --version
if errorlevel 1 (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe (
  %PY% -m venv .venv
  if errorlevel 1 goto fail
)
.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo.
echo FinanceTracker is starting at http://127.0.0.1:5000
echo Keep this window open. Press Ctrl+C to stop.
.venv\Scripts\python.exe run.py
pause
exit /b 0
:fail
echo.
echo Startup failed. Check the Python installation and internet connection.
pause
exit /b 1
