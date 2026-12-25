@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Smart QR Attendance - Setup and Run

echo ============================================================
echo   SMART QR ATTENDANCE - AUTOMATIC SETUP
echo ============================================================
echo.

where py >nul 2>nul
if not errorlevel 1 (
    if not exist ".venv\Scripts\python.exe" (
        echo Creating project virtual environment...
        py -3 -m venv .venv
        if errorlevel 1 goto :venv_failed
    )
) else (
    where python >nul 2>nul
    if errorlevel 1 goto :python_missing
    if not exist ".venv\Scripts\python.exe" (
        echo Creating project virtual environment...
        python -m venv .venv
        if errorlevel 1 goto :venv_failed
    )
)

if not exist ".venv\Scripts\python.exe" goto :venv_failed

echo.
echo Installing all required libraries from requirements.txt...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :install_failed

echo.
echo Checking Python, Flask, QR, and every PDF-report import...
".venv\Scripts\python.exe" verify_environment.py
if errorlevel 1 goto :verify_failed

echo.
echo Running isolated end-to-end smoke tests (temporary database only)...
".venv\Scripts\python.exe" self_test.py
if errorlevel 1 goto :smoke_failed

echo.
echo ============================================================
echo   ALL AUTOMATED CHECKS PASSED - STARTING THE WEBSITE
echo ============================================================
echo.
echo Open http://127.0.0.1:5000 in your browser.
echo Keep this window open while using the website.
echo Press Ctrl+C here to stop the server.
echo.
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto :run_failed

goto :end

:python_missing
echo ERROR: Python was not found.
echo Install Python 3.10 or newer from https://www.python.org/downloads/
echo During installation, enable the option to add Python to PATH.
goto :failed_pause

:venv_failed
echo ERROR: Could not create the .venv virtual environment.
echo Check that Python 3.10 or newer is installed correctly.
goto :failed_pause

:install_failed
echo ERROR: Dependency installation failed.
echo Check your internet connection, then run this file again.
echo The .env reader uses Python built-in libraries; do not install a package named dotenv.
echo The correct packages are listed in requirements.txt.
goto :failed_pause

:verify_failed
echo ERROR: One or more required imports are still unavailable.
echo Check the error printed above. Confirm this project is opened from its own folder.
goto :failed_pause

:smoke_failed
echo ERROR: One or more automated workflow tests failed.
echo Do not use this build until the failure printed above is fixed.
goto :failed_pause

:run_failed
echo The application stopped with an error. Read the traceback above.
goto :failed_pause

:failed_pause
echo.
pause
exit /b 1

:end
endlocal
