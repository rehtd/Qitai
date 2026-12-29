@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "ui=--open"
if /i "%~1"=="--headless" set "ui="
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -m qa %ui%
) else (
    where python.exe >nul 2>nul
    if errorlevel 1 (
        py -3 -B -m qa %ui%
    ) else (
        python -B -m qa %ui%
    )
)
set "result=%errorlevel%"
if defined ui if not "%result%"=="0" (
    echo 请检查窗口中的提示。环境准备说明见 docs\testing.md。
    pause
)
exit /b %result%
