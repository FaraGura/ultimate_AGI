"""Мир трёхлетки: счёт, где что лежит (и ложное убеждение), время, чувства, своё тело.

Запуск из корня проекта:  python -m pytest -q tests/test_toddler.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_toddler_"), "test_memory.db")


def test_toddler_world():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    ask = core.generate_response
    assert "три" in ask("Сколько будет два плюс один?")
    assert "Пять больше" in ask("Что больше: три или пять?")
    ask("У меня было три яблока")
    assert "осталось два" in ask("Я съел одно яблоко")
    assert "два яблока" in ask("Сколько у меня яблок?")
    ask("Я положил ключ в коробку")
    assert "в коробке" in ask("Где ключ?")
    for line in ("Маша положила мяч в корзину", "Маша ушла", "Петя переложил мяч в коробку"):
        ask(line)
    a = ask("Где Маша будет искать мяч?")
    assert "корзин" in a and "не видела" in a, a
    assert "в коробке" in ask("Где мяч?")
    assert "Вчера раньше" in ask("Что было раньше: вчера или сегодня?")
    assert ask("Если человек плачет, ему весело или грустно?").startswith("[ПОНИМАНИЕ] Грустно")
    ask("Мне подарили щенка")
    assert "Думаю, да" in ask("Как ты думаешь, я рад?")
    assert "нет тела" in ask("Покажи, где у тебя нос")
    assert "Я умею" in ask("Что ты умеешь?")
    core.shutdown()
