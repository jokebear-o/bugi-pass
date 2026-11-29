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
    echo Please install Python 3.11+ first.
    pause
    exit /b 1
  )
  set "PY=python"
)
if not exist ".env" (
  echo [NOTICE] .env file is missing. Some API and AI features will be unavailable.
  echo Copy .env.example to .env and add your own keys.
)
%PY% -c "import streamlit, streamlit_folium" >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Required Python packages are missing.
  echo Run the setup script or: py -m pip install -r requirements.txt
  pause
  exit /b 1
)
echo Starting BUGI PASS v3.14...
%PY% -m streamlit run "app/main.py"
if errorlevel 1 echo [ERROR] App stopped with a nonzero exit status.
pause
