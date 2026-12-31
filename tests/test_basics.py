"""Основа мира трёхлетки (data/core/world_basics.txt): Эхо читает обычные фразы сама и потом рассуждает.

Запуск из корня проекта:  python -m pytest -q tests/test_basics.py
"""
import os
import sys
import tempfile
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)
os.environ.pop("ECHO_SKIP_BASICS", None)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_basics_"), "test_memory.db")


def test_world_basics_are_read_and_used():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    got = core.db.fetchone("SELECT value FROM persistent_state WHERE key LIKE 'world_basics:%'")
    assert got, "основа мира не заложена"
    done, total = map(int, got[0].split("/"))
    assert done >= total - 3, got
    ask = core.generate_response
    assert "Да" in ask("Птица умеет летать?")
    assert "Нет" in ask("Пингвин умеет летать?")
    assert "Нет" in ask("Кошка умеет летать?")
    assert "в воде" in ask("Рыба живёт в воде?")
    assert "Белка живёт на дереве" in ask("Где живёт белка?")
    assert "очень большой" in ask("Что значит огромный?")
    assert "обжечься" in ask("Можно трогать огонь?")
    a = ask("Кит рыба?")
    assert "Нет" in a and "ИИ-учитель" not in a, a
    core.shutdown()
    # второй запуск — основа уже заложена, заново не читается
    core = EchoCore()
    assert core.learn_basics() == 0
    core.shutdown()
