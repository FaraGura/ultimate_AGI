@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0logs" mkdir "%~dp0logs"
set "LOG=%~dp0logs\start_echo.log"
echo [%date% %time%] start_echo.bat > "%LOG%"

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

echo [Echo] Cleaning old Language Kernel...
python -c "import sqlite3; c=sqlite3.connect('unified_memory_v14.db'); c.execute(\"DELETE FROM graph_nodes WHERE provenance_source='tabula_rasa_language'\"); c.execute(\"DELETE FROM graph_edges WHERE provenance_source='tabula_rasa_language'\"); c.commit(); print('Language Kernel cleaned')" >> "%LOG%" 2>&1

echo [Echo] Starting Echo... (log: logs\start_echo.log)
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
