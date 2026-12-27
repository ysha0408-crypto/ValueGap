@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -m pip install -q -r requirements.txt
if errorlevel 1 (echo Python 3.10+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
:menu
echo.
echo  1. Demo   2. Connection check   3. Find stocks   4. Backtest   0. Exit
set c=
set /p c="Select: "
if "%c%"=="1" %PY% valuegap.py demo
if "%c%"=="2" %PY% valuegap.py check
if "%c%"=="3" %PY% valuegap.py run
if "%c%"=="4" %PY% valuegap.py backtest
if "%c%"=="0" exit /b
goto menu
