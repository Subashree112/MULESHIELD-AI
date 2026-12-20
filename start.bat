@echo off
REM ============================================================
REM  MULESHIELD AI - start the application
REM  Open the address shown below in your browser. Close this window to stop.
REM ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title MULESHIELD AI

if not exist "venv\Scripts\python.exe" (
    echo First run: the environment is missing, so setup will run now.
    call "%~dp0setup.bat"
    if not exist "venv\Scripts\python.exe" (
        echo [ERROR] Setup did not finish. Run setup.bat, fix the message, and try again.
        pause
        exit /b 1
    )
)

echo.
echo Starting MULESHIELD AI at http://127.0.0.1:5000
echo The browser will open in a moment. Keep this window open while you use the app.
echo.
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:5000"
"venv\Scripts\python.exe" app.py
if errorlevel 1 (
    echo.
    echo [ERROR] MULESHIELD AI stopped with an error. The message above explains why.
    echo Common causes: port 5000 is already in use, or packages are missing (run setup.bat).
    pause
    exit /b 1
)
endlocal
