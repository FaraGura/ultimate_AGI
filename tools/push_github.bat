@echo off
chcp 65001 >nul
rem Отправка Эхо на GitHub (FaraGura/ultimate_AGI, ветка main).
rem Память, копии базы, журналы и ключи не отправляются (см. .gitignore).
cd /d "%~dp0.."
set "LOG=logs\push.log"
if not exist logs mkdir logs
echo [%date% %time%] push > "%LOG%"
where git >> "%LOG%" 2>&1
if errorlevel 1 (echo GIT_NOT_FOUND>> "%LOG%" & exit /b 1)
git fetch origin >> "%LOG%" 2>&1
if errorlevel 1 (echo FETCH_FAILED>> "%LOG%" & exit /b 1)
git status -sb >> "%LOG%" 2>&1
git rm -r --cached --ignore-unmatch -q echo_core/data/conceptnet_ru_filtered.csv >> "%LOG%" 2>&1
git add -A >> "%LOG%" 2>&1
powershell -NoProfile -Command "$big = git diff --cached --name-only --diff-filter=AM | Where-Object { (Test-Path -LiteralPath $_) -and ((Get-Item -LiteralPath $_).Length -gt 50MB) }; if ($big) { 'TOO_BIG:'; $big; exit 1 }" >> "%LOG%" 2>&1
if errorlevel 1 (echo ABORT_BIG_FILES>> "%LOG%" & git reset -q >> "%LOG%" 2>&1 & exit /b 1)
echo --- staged --->> "%LOG%"
git diff --cached --stat >> "%LOG%" 2>&1
git commit -F tools\commit_message.txt >> "%LOG%" 2>&1
git push origin main >> "%LOG%" 2>&1
if errorlevel 1 (echo PUSH_FAILED>> "%LOG%" & exit /b 1)
git log --oneline -3 >> "%LOG%" 2>&1
echo PUSH_OK>> "%LOG%"
