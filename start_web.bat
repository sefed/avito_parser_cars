@echo off
setlocal
chcp 65001 >nul
title Autoscope
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Не найдено окружение .venv. См. README.md.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 web_app.py --open
if errorlevel 1 (
    echo Проверьте установку библиотек: .venv\Scripts\python.exe -m pip install -r requirements-web.txt
    pause
)
popd
