@echo off
setlocal
cd /d "%~dp0"

rem Keep Python and pytest caches out of the project folder.
set "PYTHONDONTWRITEBYTECODE=1"
py -B -m pytest -p no:cacheprovider -q
set "TEST_EXIT_CODE=%ERRORLEVEL%"

echo.
if "%TEST_EXIT_CODE%"=="0" (
    echo All automated tests passed.
) else (
    echo Automated tests failed. Exit code: %TEST_EXIT_CODE%
)
echo.
pause
exit /b %TEST_EXIT_CODE%
