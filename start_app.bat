@echo off
REM ========================================================
REM SuperPOS Startup Script
REM Standalone launcher that enters the virtual environment
REM and executes main.py.
REM ========================================================

REM temp changes

REM second change
setlocal enabledelayedexpansion


REM Set working directory to the directory containing this script
cd /d "%~dp0"

REM Detect virtual environment folder (.venv or venv)
set "VENV_DIR="
if exist "%~dp0.venv\Scripts\activate.bat" (
    set "VENV_DIR=%~dp0.venv"
) else if exist "%~dp0venv\Scripts\activate.bat" (
    set "VENV_DIR=%~dp0venv"
)

if "%VENV_DIR%"=="" (
    echo.
    echo ========================================================
    echo ERROR: Python virtual environment was not found!
    echo Looked for:
    echo   - "%~dp0.venv"
    echo   - "%~dp0venv"
    echo.
    echo Please make sure the virtual environment exists before running.
    echo ========================================================
    echo.
    pause
    exit /b 1
)

echo Activating virtual environment (%VENV_DIR%)...
call "%VENV_DIR%\Scripts\activate.bat"

REM Ensure VIRTUAL_ENV and PATH point to the current project's virtual environment
set "VIRTUAL_ENV=%VENV_DIR%"
set "PATH=%VENV_DIR%\Scripts;%PATH%"

echo Starting SuperPOS (main.py)...
"%VENV_DIR%\Scripts\python.exe" main.py %*

set "APP_EXIT_CODE=%ERRORLEVEL%"
if %APP_EXIT_CODE% NEQ 0 (
    echo.
    echo ========================================================
    echo SuperPOS exited with error code %APP_EXIT_CODE%.
    echo ========================================================
    pause
)

exit /b %APP_EXIT_CODE%
