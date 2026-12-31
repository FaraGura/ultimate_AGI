"""Доверие по свидетельствам (NARS) и доступность воспоминаний (ACT-R).

Запуск из корня проекта:  python -m pytest -q tests/test_trust_memory.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_trust_"), "test_memory.db")

from memory.evidence import truth, expectation, deduction


def test_truth_functions():
    f, c = truth(4.0, 0.0)                       # одно слово человека
    assert abs(expectation(f, c) - 0.9) < 1e-6
    f, c = truth(0.25, 0.0)                      # одно слово ИИ-учителя
    assert abs(expectation(f, c) - 0.6) < 1e-6
    f, c = truth(4.0, 4.0)                       # мнения разошлись
    assert abs(expectation(f, c) - 0.5) < 1e-6
    f, c = deduction(1.0, 0.8, 1.0, 0.8)         # вывод по цепочке слабее обоих звеньев
    assert c < 0.8


def test_teacher_does_not_override_person():
    from echo_core.echo_core import EchoCore
    core = EchoCore()

    def teach(x):
        core.set_teaching_mode(True)
        core.generate_response(x)
        core.set_teaching_mode(False)

    core.generate_response("Меня зовут Сёма")
    teach("Страус умеет летать")
    a = core.generate_response("Страус умеет летать?")
    assert "ИИ-учитель" in a, a                  # слабое свидетельство — с оговоркой
    core.generate_response("Страус не умеет летать")
    for _ in range(3):                           # учитель повторяет — это почти одно свидетельство
        teach("Страус умеет летать")
    a = core.generate_response("Страус умеет летать?")
    assert "Нет" in a, a
    # человек подтвердил то, что говорил учитель — сомнение уходит
    teach("Кит — это млекопитающее")
    assert "ИИ-учитель" in core.generate_response("Кит млекопитающее?")
    core.generate_response("Кит — это млекопитающее")
    a = core.generate_response("Кит млекопитающее?")
    assert a.startswith("[ВЫВОД] Да") and "ИИ-учитель" not in a, a
    e, why = core.evidence.explain("кит", "IS_A", "млекопитающее")
    assert e > 0.9 and "Сёма" in why, (e, why)
    core.shutdown()


def test_activation_fades_and_returns():
    from memory.activation import Activation
    import sqlite3
    import time

    class DB:
        def __init__(self):
            self.c = sqlite3.connect(":memory:")

        def execute(self, q, p=()):
            self.c.execute(q, p)
            self.c.commit()

        def fetchone(self, q, p=()):
            return self.c.execute(q, p).fetchone()

    act = Activation(DB())
    now = time.time()
    act.use("кот", "IS_A", "животное", now - 30 * 24 * 3600)      # выучено месяц назад, больше не нужно
    act.use("кот", "CAN_DO", "мяукать", now - 30 * 24 * 3600)
    for k in range(5):                                            # а это вспоминали часто и недавно
        act.use("кот", "CAN_DO", "мяукать", now - k * 3600)
    old = act.of("кот", "IS_A", "животное", now)
    fresh = act.of("кот", "CAN_DO", "мяукать", now)
    assert fresh > old
    order = act.rank([("кот", "IS_A", "животное"), ("кот", "CAN_DO", "мяукать"), ("кот", "HAS", "хвост")])
    assert order[0] == ("кот", "CAN_DO", "мяукать") and order[-1] == ("кот", "HAS", "хвост")


if __name__ == "__main__":
    test_truth_functions()
    test_teacher_does_not_override_person()
    test_activation_fades_and_returns()
    print("OK")
