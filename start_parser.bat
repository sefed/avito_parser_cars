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

set "PARSER_PYTHON=.venv\Scripts\python.exe"
if exist ".venv-parser\Scripts\python.exe" set "PARSER_PYTHON=.venv-parser\Scripts\python.exe"
if not exist "%PARSER_PYTHON%" (
    echo Не найден Python: %PARSER_PYTHON%
    echo Установите окружение по инструкции в README.md.
    popd
    pause
    exit /b 1
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if exist ".env.cmd" (
    call ".env.cmd"
    echo Настройки PostgreSQL загружены из .env.cmd.
)
echo Запуск парсера автомобилей Авито...
echo По умолчанию данные сохраняются в SQLite и CSV.
echo При проверке пройдите её в Edge, затем нажмите Enter в этом окне.
echo Для остановки парсера нажмите Ctrl+C.
echo.

set "FILTER_ARGS="
set "LIMIT_ARGS="
if not "%~1"=="" goto run_parser
set "FILTER_ARGS=--select-filters"

:ask_limit
set "AVITO_LAUNCH_LIMIT="
set /p "AVITO_LAUNCH_LIMIT=Сколько объявлений обработать? Enter — без ограничения: "
if not defined AVITO_LAUNCH_LIMIT goto run_parser
"%PARSER_PYTHON%" -c "import os, re, sys; value = os.environ['AVITO_LAUNCH_LIMIT']; sys.exit(0 if re.fullmatch(r'[0-9]+', value) and any(c != '0' for c in value) else 1)" <nul
if errorlevel 1 (
    echo Введите целое число больше нуля или нажмите Enter.
    goto ask_limit
)
set "LIMIT_ARGS=--limit %AVITO_LAUNCH_LIMIT%"

:run_parser
"%PARSER_PYTHON%" main.py --browser msedge --stealth --manual-challenge --interval 6 --debug %FILTER_ARGS% %LIMIT_ARGS% %*
set "PARSER_EXIT=%ERRORLEVEL%"

echo.
echo Парсер завершён. Код: %PARSER_EXIT%
if "%PARSER_EXIT%"=="0" if exist "output\cars.csv" echo Таблица машин: "%CD%\output\cars.csv"
echo Логи запусков: "%CD%\output\logs"
popd
pause
exit /b %PARSER_EXIT%
