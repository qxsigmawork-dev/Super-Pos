@echo off
REM SuperPOS WhatsApp Bridge Startup Script
REM This script starts the headless WhatsApp microservice on http://127.0.0.1:3000

setlocal enabledelayedexpansion

REM Get the directory where this script is located
set SCRIPT_DIR=%~dp0

REM Change to SuperPOS directory
cd /d "%SCRIPT_DIR%"

REM Check if node is installed
where node >nul 2>nul
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ERROR: Node.js is not installed or not in PATH
    echo Please install Node.js from https://nodejs.org/
    echo.
    pause
    exit /b 1
)

REM Check if dependencies are installed
if not exist "node_modules" (
    echo.
    echo Installing WhatsApp Bridge dependencies...
    echo This may take a minute...
    echo.
    call npm install
    if %ERRORLEVEL% NEQ 0 (
        echo ERROR: Failed to install dependencies
        pause
        exit /b 1
    )
)

REM Check if port 3000 is already in use
echo Checking if port 3000 is available...
netstat -ano | find ":3000" >nul
if %ERRORLEVEL% EQU 0 (
    echo.
    echo WARNING: Port 3000 is already in use!
    echo Looking for existing WhatsApp Bridge process...
    tasklist | find "node.exe" >nul
    if %ERRORLEVEL% EQU 0 (
        echo WhatsApp Bridge is already running.
        echo.
        echo To stop it, use: taskkill /IM node.exe /F
        echo.
        pause
        exit /b 0
    ) else (
        echo Another application is using port 3000.
        echo Please change the PORT in whatsapp_bridge.js
        pause
        exit /b 1
    )
)

REM Display startup info
echo.
echo ========================================
echo SuperPOS WhatsApp Bridge
echo ========================================
echo.
echo Starting headless WhatsApp microservice...
echo Listening on: http://127.0.0.1:3000
echo.
echo Endpoints:
echo   GET  /health  - Health check
echo   GET  /status  - Connection status
echo   GET  /qr      - QR code for pairing
echo   POST /send    - Send WhatsApp message
echo.
echo Press Ctrl+C to stop the bridge
echo.
echo Logs: %APPDATA%\SuperPOS_WhatsApp_Bridge.log
echo.
echo ========================================
echo.

REM Start the bridge
call node whatsapp_bridge.js

REM If we get here, the bridge stopped unexpectedly
echo.
echo WhatsApp Bridge stopped.
echo.
pause
