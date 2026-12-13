@echo off
setlocal

if "%~6"=="" exit /b 2
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass ^
  -File "%~dp0updater.ps1" ^
  -ProcessId "%~1" ^
  -ArchivePath "%~2" ^
  -InstallDirectory "%~3" ^
  -DatabaseBackupPath "%~4" ^
  -ExpectedVersion "%~5" ^
  -ExpectedChannel "%~6"
exit /b %ERRORLEVEL%
