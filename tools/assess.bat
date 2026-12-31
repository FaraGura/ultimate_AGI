@echo off
chcp 65001 >nul
rem Оценка Эхо на копии памяти (настоящая база не меняется). Результат: logs\assess.log
cd /d "%~dp0.."
if not exist logs mkdir logs
set "PYTHONPATH=%~dp0..\echo_core\libs;%PYTHONPATH%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
python tools\assess.py
