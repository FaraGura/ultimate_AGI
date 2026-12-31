@echo off
chcp 65001 >nul
rem Урок «слова и значения» на настоящей памяти Эхо. Результат: logs\train_words.log
cd /d "%~dp0.."
if not exist logs mkdir logs
rem Окно Эхо (main.py из этой папки) должно быть закрыто: два ядра на одной базе мешают друг другу
powershell -NoProfile -Command "$root = (Resolve-Path '.').Path; $p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*main.py*' -and ($_.CommandLine -like ('*' + $root + '*') -or $_.CommandLine -notlike '*\*') }; if ($p) { $p | ForEach-Object { 'ECHO_RUNNING pid=' + $_.ProcessId + ' ' + $_.CommandLine } | Out-File -Encoding utf8 logs\train_words.log; exit 1 } else { exit 0 }"
if errorlevel 1 exit /b 1
set "PYTHONPATH=%~dp0..\echo_core\libs;%PYTHONPATH%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
python tools\train_words.py
