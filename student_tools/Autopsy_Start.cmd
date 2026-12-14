@echo off
powershell.exe -NoProfile -File "%~dp0Autopsy_Start.ps1"
if errorlevel 1 pause
