@echo off
setlocal
if not defined QITAI_STATION_DATA set "QITAI_STATION_DATA=%LOCALAPPDATA%\Qitai-Station\.station"
"%~dp0runtime\python.exe" -I -B -X utf8 "%~dp0app\share_station.py" %*
exit /b %ERRORLEVEL%
