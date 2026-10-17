@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist council_config.json (
    copy council_config.example.json council_config.json >nul
    echo [Совет] Создан council_config.json. Впишите ключи и включите участников, затем запустите снова.
    notepad council_config.json
    exit /b 0
)
python council.py
if errorlevel 1 pause
