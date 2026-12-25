@echo off
setlocal
cd /d "%~dp0"
title Smart QR Attendance - Gmail OTP Setup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0CONFIGURE_GMAIL.ps1"
if errorlevel 1 (
    echo.
    echo Gmail setup was not completed. Review the message above.
    pause
    exit /b 1
)
echo.
pause
endlocal
