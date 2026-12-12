@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\remove.ps1"
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
