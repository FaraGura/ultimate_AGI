"""Тест уровней памяти: ядро, эпизоды, навыки, консолидация, распределение по уровням.

Запуск из корня проекта:  python tests/test_memory_levels.py
Использует временную базу — рабочую unified_memory_v14.db не трогает.
"""
import os
import sys
import tempfile
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_lvl_"), "test_memory.db")

from echo_core.echo_core import EchoCore


def session(lines):
    core = EchoCore()
    out = [core.generate_response(x) for x in lines]
    return core, out


def close(core):
    core.shutdown()


def test_core_rules_work_for_anything():
    core, a = session(["Что будет, если холодное согреть?", "Что будет, если холодный чай согреть?",
                       "Почему трава мокрая?", "Если чашка мокрая, что это значит?",
                       "Что будет, если уронить чашку?", "Что будет, если помыть грязную тарелку?"])
    assert "тёплым" in a[0], a[0]
    assert "теплее" in a[1] and "тёплым" in a[1], a[1]
    assert "касалась жидкости" in a[2] and "дождь" in a[2], a[2]
    assert "касалась жидкости" in a[3], a[3]
    assert "упадёт" in a[4] and "разбиться" in a[4], a[4]
    assert "чище" in a[5] and "мокрее" in a[5], a[5]
    close(core)


def test_episodes_procedures_and_levels_persist():
    core, a = session(["Кошка это животное", "Вчера моя кошка разбила чашку",
                       "Чтобы заварить чай, нужно вскипятить воду, положить заварку и залить кипятком"])
    assert "Запомнила, что случилось" in a[1] and "разбитая" in a[1], a[1]
    assert "Запомнила, как заварить чай" in a[2], a[2]
    lv = dict(core.db.fetchall("SELECT subject||'|'||relation, level FROM learning_journal"))
    assert lv.get("кошка|IS_A") == "semantic", lv
    assert lv.get("усталость|HAS_PROPERTY") == "affective"
    assert lv.get("спасибо|MEANS") == "language"
    assert lv.get("эхо|CAN_DO") == "self"
    # эпизод НЕ стал общим знанием «кошка может разбить»
    assert not core.db.fetchone("SELECT 1 FROM learning_journal WHERE subject='кошка' AND relation='CAN_DO'")
    close(core)
    core, b = session(["Что случилось с чашкой?", "Что было вчера?", "Как заварить чай?", "Как устроена твоя память?"])
    assert "разбила чашку" in b[0] and "разбитая" in b[0], b[0]
    assert "разбила" in b[1], b[1]
    assert "1) вскипятить воду" in b[2], b[2]
    assert "эпизоды" in b[3] and "навыки" in b[3] and "ядро" in b[3], b[3]
    close(core)


def test_sleep_turns_repeated_episodes_into_knowledge():
    core, _ = session(["Вчера собака съела кашу", "Сегодня собака съела кашу", "Утром собака съела кашу"])
    report = core.run_sleep_phase()
    assert "Перенесла из эпизодов в знания" in report, report
    answer = core.generate_response("Что умеет собака?")
    assert "съесть кашу" in answer, answer
    close(core)


if __name__ == "__main__":
    for t in (test_core_rules_work_for_anything, test_episodes_procedures_and_levels_persist,
              test_sleep_turns_repeated_episodes_into_knowledge):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Память разложена по уровням ===")
