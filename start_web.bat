@echo off
setlocal
chcp 65001 >nul
title Autoscope
pushd "%~dp0" || exit /b 1
set "WEB_PYTHON=.venv\Scripts\python.exe"
if exist ".venv-pricing\Scripts\python.exe" set "WEB_PYTHON=.venv-pricing\Scripts\python.exe"
if not exist "%WEB_PYTHON%" (
    echo Не найдено окружение Python. См. README.md.
    pause
    exit /b 1
)
if "%~1"=="--no-open" (
    "%WEB_PYTHON%" -X utf8 web_app.py
) else (
    "%WEB_PYTHON%" -X utf8 web_app.py --open
)
if errorlevel 1 (
    echo Проверьте установку библиотек: %WEB_PYTHON% -m pip install -r requirements-web.txt
    pause
)
popd
