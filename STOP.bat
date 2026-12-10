@echo off
setlocal
title ALGENT
chcp 65001 >nul
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launch.ps1" -Action stop
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
