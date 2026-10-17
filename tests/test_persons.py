"""Тест: Эхо различает собеседников как отдельных людей — через смысл фраз, а не шаблоны.

Запуск из корня проекта:  python tests/test_persons.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_persons_"), "test_memory.db")

from echo_core.echo_core import EchoCore


def test_people_are_separate():
    core = EchoCore()
    say = core.generate_response
    assert "Приятно познакомиться, Сёма" in say("Меня зовут Сёма")
    say("Мне нравятся собаки")
    a = say("Я не Сёма, я Claude")
    assert "Приятно познакомиться, Claude" in a and "отдельно" in a, a
    me = say("Кто я?")
    assert "Claude" in me and "собак" not in me, me          # вкусы Сёмы — не мои
    assert "Сёма любит чай" in say("Сёма любит чай")
    sema = say("Что любит Сёма?")
    assert "собак" in sema and "чай" in sema, sema
    people = say("Кого ты знаешь?")
    assert "Сёма" in people and "Claude (это ты)" in people, people
    assert "С возвращением, Сёма" in say("Это снова Сёма")
    assert "собак" in say("Что я люблю?")
    ask = say("Меня зовут Семён")
    assert "другой" in ask and "исправь" in ask, ask
    assert "Семён" in say("исправь")
    assert "Семён" in say("Кто я?")
    who = say("Я не Семён")
    assert "кто ты" in who.lower(), who
    assert "Приятно познакомиться, Петя" in say("Петя")
    core.shutdown()


def test_one_mechanism_for_different_wordings():
    core = EchoCore()
    say = core.generate_response
    say("Меня зовут Сёма")
    say("Я люблю чай")                      # «люблю» — тот же смысл, что «мне нравится»
    for q in ("Что я люблю?", "Что мне нравится?", "Что ты знаешь обо мне?"):
        assert "чай" in say(q), q
    core.shutdown()


if __name__ == "__main__":
    for t in (test_people_are_separate, test_one_mechanism_for_different_wordings):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Эхо различает людей ===")
