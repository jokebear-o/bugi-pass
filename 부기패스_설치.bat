@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  set "PY=py"
) else (
  where python >nul 2>&1
  if errorlevel 1 (
    echo [ERROR] Python is not installed or not on PATH.
    echo Please install Python 3.11+ and retry.
    pause
    exit /b 1
  )
  set "PY=python"
)
echo Installing requirements for BUGI PASS...
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Dependency installation failed.
  pause
  exit /b 1
)
echo [OK] Dependencies installed. Add keys in .env and launch the app.
pause
