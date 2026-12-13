@echo off
setlocal

if "%~7"=="" exit /b 2
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass ^
  -File "%~dp0updater.ps1" ^
  -ProcessId "%~1" ^
  -ArchivePath "%~2" ^
  -InstallDirectory "%~3" ^
  -DatabaseBackupPath "%~4" ^
  -ExpectedVersion "%~5" ^
  -ExpectedBaseVersion "%~6" ^
  -ExpectedChannel "%~7"
exit /b %ERRORLEVEL%
