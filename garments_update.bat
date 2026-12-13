@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo ERROR: Project virtual environment not found at:
    echo   %PYTHON%
    exit /b 1
)

"%PYTHON%" "%~dp0release_garments.py" %*
exit /b %ERRORLEVEL%
