@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
if not exist ".state\" mkdir ".state"
if not exist ".state\" (
    echo 无法写入栖台文件夹，请检查文件夹权限。
    pause
    exit /b 1
)
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B desktop.py --open >>".state\launcher.log" 2>&1
    if not errorlevel 1 exit /b 0
    if errorlevel 10 goto failed
)
python -B desktop.py --open >>".state\launcher.log" 2>&1
if "%errorlevel%"=="0" exit /b 0
if "%errorlevel%"=="10" goto failed
py -3 -B desktop.py --open >>".state\launcher.log" 2>&1
if "%errorlevel%"=="0" exit /b 0
if "%errorlevel%"=="10" goto failed
echo 栖台需要 Python 3.10 或更新版本，以及 aiohttp 3.12 或更新版本。
echo 安装 Python 后，请用对应解释器运行以下命令，再双击启动。
echo python -m pip install -r requirements.txt
goto details

:failed
echo 未能打开栖台。如果 http://localhost:8787 无法访问，请检查 8787 端口是否被占用。

:details
echo 详细日志保存在 "%~dp0.state\launcher.log"
pause
exit /b 1
