@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist "%~dp0logs" mkdir "%~dp0logs" >nul 2>&1
set "LOG=%~dp0logs\start_echo.log"
rem If the log cannot be opened (locked or access denied), fall back to %TEMP%
echo. >> "%LOG%" 2>nul || set "LOG=%TEMP%\echo_start.log"
echo [%date% %time%] start_echo.bat > "%LOG%" 2>nul

python --version >nul 2>&1
if errorlevel 1 (
    echo [Echo] Python not found. Install Python 3.11.
    echo [Echo] Python not found >> "%LOG%"
    pause
    exit /b 1
)
if not exist "%~dp0main.py" (
    echo [Echo] main.py not found in %~dp0
    echo [Echo] main.py not found >> "%LOG%"
    pause
    exit /b 1
)

set "PYTHONPATH=%~dp0echo_core\libs;%PYTHONPATH%"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONIOENCODING=utf-8"

echo [Echo] Language Kernel will be checked and loaded by EchoCore.

echo [Echo] Starting Echo... (log: %LOG%)
python -X faulthandler "%~dp0main.py" >> "%LOG%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"
echo [%date% %time%] exit code %EXIT_CODE% >> "%LOG%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [Echo] Echo stopped with error %EXIT_CODE%. Last lines of the log:
    powershell -NoProfile -Command "Get-Content -Encoding UTF8 -Tail 25 '%LOG%'"
    pause
)
endlocal
exit /b %EXIT_CODE%
