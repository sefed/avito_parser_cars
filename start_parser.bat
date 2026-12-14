@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
title Avito Cars Parser

pushd "%~dp0"
if errorlevel 1 (
    echo Cannot open the parser folder.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Не найден Python: .venv\Scripts\python.exe
    echo Установите окружение по инструкции в README.md.
    popd
    pause
    exit /b 1
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
echo Запуск парсера автомобилей Авито...
echo По умолчанию данные сохраняются в SQLite и CSV.
echo При проверке пройдите её в Edge, затем нажмите Enter в этом окне.
echo Для остановки парсера нажмите Ctrl+C.
echo.

set "FILTER_ARGS="
if "%~1"=="" set "FILTER_ARGS=--select-filters"
".venv\Scripts\python.exe" main.py --browser msedge --stealth --manual-challenge --interval 6 --debug %FILTER_ARGS% %*
set "PARSER_EXIT=%ERRORLEVEL%"

echo.
echo Парсер завершён. Код: %PARSER_EXIT%
if "%PARSER_EXIT%"=="0" if exist "output\cars.csv" echo Таблица машин: "%CD%\output\cars.csv"
echo Логи запусков: "%CD%\output\logs"
popd
pause
exit /b %PARSER_EXIT%
