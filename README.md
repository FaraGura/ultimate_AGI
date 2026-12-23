# Эхо (ultimate_AGI)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Символьный ИИ на Python без языковой модели во время работы. Знания — граф в SQLite,
понимание речи — разбор фраз в смысл (pymorphy3), ответы строятся грамматикой,
а не шаблонами. Цель проекта — «кремниевая форма жизни»: обучаемость, память,
осознанность, рассуждение и личность.

## Устройство

```
main.py                 окно (tkinter): чат, панель памяти, уровни памяти, «Разум», действия
echo_core/              ядро: граф знаний, вывод, причины, обучение, учитель (LM Studio), сон
speech/                 речь: разбор фразы в смысл (frames), смысл → память/ответ (semantics),
                        понимание собеседника, чувства, взаимность (understanding)
memory/                 память: база, уровни памяти, эпизоды, навыки, люди, подкорка,
                        ядро-правила мира (core_schemas), метапамять, защита и обзор во сне
mind/                   разум: понимание своих действий (что/зачем/как), оценка последствий
                        с выученной надёжностью способов, внутренний диалог, план объяснения
conceptual_core/, core_types/, language/, runtime/, utils/   вспомогательные слои
consilium/              «Совет ИИ» — отдельный инструмент (ключи в council_config.json, не в git)
tools/                  разовые утилиты: диагностика, импорт ConceptNet, миграции
tests/                  тесты
docs/                   описание уровней памяти и разума
```

Подробно: [карта сквозных механик](docs/Карта_механик.md), [уровни памяти](docs/Память_уровни.md), [разум](docs/Разум.md).

## Запуск

```bat
setup_new_pc.bat     :: один раз на новом компьютере: зависимости и проверка морфологии
start_echo.bat       :: запуск окна Эхо (журнал запуска: logs\start_echo.log)
```

Нужен Python 3.11+. Обязательная зависимость — `pymorphy3`, остальное по желанию
(см. `requirements.txt`). Учитель для уроков — LM Studio (необязателен).

## Тесты

```bat
python tests\test_understanding.py
python tests\test_mind.py
python tests\test_memory_levels.py
python tests\test_memory_awareness.py
python tests\test_memory_persistence.py
python tests\test_persons.py
python tests\test_runtime_smoke.py
```

Тесты работают на временной базе и рабочую память Эхо не трогают.

## Что не хранится в репозитории

База памяти (`unified_memory_v14.db`), её копии (`_backups/`), снимки выученного
(`data/snapshots/`), журналы, модели и окружения — это личное и большое, см. `.gitignore`.
Пути можно переопределить переменными окружения (`ECHO_DB_PATH`, `ECHO_LOG_DIR` и др.,
см. `project_paths.py`).
