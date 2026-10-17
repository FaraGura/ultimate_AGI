@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Подготовка нового компьютера для Эхо: проверяет Python и ставит зависимости.

python --version >nul 2>&1
if errorlevel 1 (
    echo [Echo] Python не найден. Установи Python 3.11 с python.org и отметь "Add python.exe to PATH".
    pause
    exit /b 1
)
python --version

echo [Echo] Обновляю pip...
python -m pip install --upgrade pip

echo [Echo] Ставлю зависимости из requirements.txt...
python -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo [Echo] Не удалось поставить зависимости. Проверь интернет и повтори.
    pause
    exit /b 1
)

echo [Echo] Проверяю морфологию...
python -c "import pymorphy3; m=pymorphy3.MorphAnalyzer(); print(\"pymorphy3 OK:\", m.parse(\"кошки\")[0].normal_form)"
if errorlevel 1 (
    echo [Echo] pymorphy3 не работает — Эхо не сможет понимать фразы.
    pause
    exit /b 1
)

echo.
echo [Echo] Готово. Запускай start_echo.bat
pause
endlocal
