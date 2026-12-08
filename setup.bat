@echo off
rem musicPDF setup for Windows: double-click this file.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
set rc=%errorlevel%
if not "%rc%"=="0" (echo. & echo Setup failed: see the message above.)
if not defined CI pause
exit /b %rc%
