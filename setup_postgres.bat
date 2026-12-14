@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -X utf8 setup_postgres.py
set "RESULT=%ERRORLEVEL%"
popd
pause
exit /b %RESULT%
