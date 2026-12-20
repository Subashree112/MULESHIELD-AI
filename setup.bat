@echo off
REM ============================================================
REM  MULESHIELD AI - setup (run once; needs internet for packages)
REM  Usage:  setup.bat        create the environment, install packages, prepare the database
REM          setup.bat /test  the same, then run the automated tests
REM  The database is never overwritten. Sample data is loaded only if the database is empty.
REM ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title MULESHIELD AI - Setup

echo.
echo === MULESHIELD AI setup ===
echo.

REM --- 1. Find Python 3.12 (falls back to any python, with a warning) ---
set "PY_CMD="
py -3.12 --version >nul 2>nul && set "PY_CMD=py -3.12"
if not defined PY_CMD (
    python --version >nul 2>nul && set "PY_CMD=python"
)
if not defined PY_CMD (
    echo [ERROR] Python was not found on this computer.
    echo   1. Install Python 3.12 from https://www.python.org/downloads/
    echo   2. Tick "Add python.exe to PATH" during installation.
    echo   3. Run setup.bat again.
    goto :fail
)
%PY_CMD% --version
%PY_CMD% -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>nul
if errorlevel 1 echo [WARNING] Python 3.12 is recommended. The app was built and tested with 3.12.

REM --- 2. Create the virtual environment, or reuse it -----------------
if exist "venv\Scripts\python.exe" (
    echo Reusing the existing virtual environment in "venv".
) else (
    echo Creating the virtual environment in "venv" ...
    %PY_CMD% -m venv venv
    if errorlevel 1 (
        echo [ERROR] Could not create the virtual environment.
        goto :fail
    )
)

REM --- 3. Install the packages -----------------------------------------
echo.
echo Installing packages from requirements.txt ...
"venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Package installation failed. Check your internet connection and run setup.bat again.
    goto :fail
)

REM --- 4. Prepare the database (creates it, or upgrades it; never overwrites data) ---
echo.
echo Preparing the database ...
"venv\Scripts\python.exe" manage.py init
if errorlevel 1 (
    echo [ERROR] The database could not be prepared. The message above explains why.
    goto :fail
)

REM --- 5. Optional: run the automated tests -----------------------------
if /I "%~1"=="/test" (
    echo.
    echo Running the automated tests ...
    "venv\Scripts\python.exe" -m pytest -q
    if errorlevel 1 (
        echo [WARNING] Some tests failed. See the messages above.
        goto :fail
    )
)

echo.
echo === Setup complete. Double-click start.bat to open MULESHIELD AI. ===
echo.
pause
endlocal
exit /b 0

:fail
echo.
echo Setup did not finish. Fix the message above, then run setup.bat again.
pause
endlocal
exit /b 1
