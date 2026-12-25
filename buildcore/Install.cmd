@echo off
setlocal EnableExtensions
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Mode Install
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="3" echo Installed with shortcut warnings. See details above.
if not "%RESULT%"=="0" if not "%RESULT%"=="3" echo Installation failed. Close YouTube Downloader and check the error above.
pause
exit /b %RESULT%
