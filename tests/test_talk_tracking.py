"""Слежение за разговором: повторы, мой вопрос без ответа, чувство с причиной, сказка, цвет.

Запуск из корня проекта:  python -m pytest -q tests/test_talk_tracking.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_talk_"), "test_memory.db")


def test_conversation_tracking():
    from echo_core.echo_core import EchoCore
    core = EchoCore()
    ask = core.generate_response
    ask("Привет!")
    assert "уже здоровались" in ask("Привет!")
    assert "Почему тебе грустно?" in ask("Мне грустно")
    ask("Два плюс два?")
    a = ask("Два плюс два?")
    assert "уже спрашивал" in a and "четыре" in a
    assert "так и не ответил: почему тебе грустно" in a
    assert "3-й раз" in ask("Два плюс два?")
    assert "Решить уравнение я пока не умею" in ask("Реши уравнение x+2=5")
    assert "нет тела" in ask("Умеешь летать?")
    b = ask("Мне скучно, потому что идёт дождь")
    assert "потому что идёт дождь" in b, b
    assert "идёт дождь" in ask("Почему мне скучно?")
    ask("Небо голубое")
    assert "Небо голубое" in ask("Какого цвета небо?")
    ask("Ёж — это животное")
    ask("Заяц — это животное")
    assert "конец" in ask("Расскажи сказку")
    assert "сказки" in ask("О чём мы говорили?")
    core.shutdown()
