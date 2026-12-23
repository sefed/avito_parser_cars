@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 exit /b 1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist ".venv-pricing\Scripts\python.exe" (
    echo Не найдено окружение .venv-pricing. См. PRICING.md.
    popd
    pause
    exit /b 1
)
if not exist "output\pricing\model\weights.pt" (
    echo Модель ещё не обучена. См. PRICING.md.
    popd
    pause
    exit /b 1
)
echo Оценка автомобиля: http://127.0.0.1:8765
echo Для остановки нажмите Ctrl+C.
".venv-pricing\Scripts\python.exe" -m pricing.serve %*
set "MODEL_EXIT=%ERRORLEVEL%"
popd
pause
exit /b %MODEL_EXIT%
