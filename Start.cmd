@echo off
setlocal
pushd "%~dp0" || exit /b 1
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" goto active
if exist ".venv-release\Scripts\python.exe" goto release
py -3 vod_downloader.py %*
goto done
:active
"%VIRTUAL_ENV%\Scripts\python.exe" vod_downloader.py %*
goto done
:release
".venv-release\Scripts\python.exe" vod_downloader.py %*
:done
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
