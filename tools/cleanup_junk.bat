@echo off
chcp 65001 >nul
rem Чистка проекта Эхо: мусор переносится в _to_delete (не удаляется!).
rem Посмотри содержимое _to_delete и удали папку сам, когда убедишься.
cd /d "%~dp0.."
set "BIN=_to_delete"
set "LOG=logs\cleanup.log"
if not exist logs mkdir logs
if not exist "%BIN%" mkdir "%BIN%"
if not exist "%BIN%\_backups" mkdir "%BIN%\_backups"
if not exist "%BIN%\data" mkdir "%BIN%\data"
if not exist "%BIN%\tests" mkdir "%BIN%\tests"
echo [%date% %time%] cleanup > "%LOG%"

for %%F in ("чёто.txt" memory_retrieval_result.txt tmp_verify.py test_core_logic.py echo_manifest.json migrate_schema.py seed_identity.py filter_conceptnet.py inspect_conceptnet.py architecture.txt causal_graph_export.json echo_export_*.json) do (
    if exist "%%~F" (move /y "%%~F" "%BIN%\" >nul && echo moved %%~F>> "%LOG%")
)
if exist "tests\test_core_v14.py" (move /y "tests\test_core_v14.py" "%BIN%\tests\" >nul && echo moved tests\test_core_v14.py>> "%LOG%")
if exist "data\core_axioms.md" (move /y "data\core_axioms.md" "%BIN%\data\" >nul && echo moved data\core_axioms.md>> "%LOG%")
if exist "data\logs" (move /y "data\logs" "%BIN%\data\" >nul && echo moved data\logs>> "%LOG%")
if exist "libs" (rd "libs" 2>nul && echo removed empty libs>> "%LOG%")
if exist "echo_win_pack.spec" (move /y "echo_win_pack.spec" "legacy\" >nul && echo moved echo_win_pack.spec to legacy>> "%LOG%")

rem Старые копии кода из _backups: весь код теперь в git (копии баз памяти НЕ трогаем)
for /d %%D in ("_backups\before_*") do (move /y "%%D" "%BIN%\_backups\" >nul && echo moved %%D>> "%LOG%")
for %%F in ("_backups\*.zip" "_backups\start_echo_original.bat") do (
    if exist "%%~F" (move /y "%%~F" "%BIN%\_backups\" >nul && echo moved %%~F>> "%LOG%")
)
echo done>> "%LOG%"
