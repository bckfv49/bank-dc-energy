@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Energy - local server
if not exist "runtime\python.exe" goto failed
"runtime\python.exe" -X utf8 -B "launch.py" --normal
if errorlevel 1 goto failed
exit /b 0
:failed
echo Please extract the entire ZIP first. Backup: open Energy-Demo.html in Edge or Chrome.
pause
exit /b 1
