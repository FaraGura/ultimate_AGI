"""Понимание слов, а не сборка предложений: после урока «слова и значения»
Эхо отвечает на вопросы, которых в уроке не было.

Запуск из корня проекта:  python tests/test_word_meanings.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_words_"), "test_memory.db")

from echo_core.echo_core import EchoCore
from tools.curriculum_words import EXAM, LESSON, check


def test_lesson_then_exam():
    core = EchoCore()
    for line in LESSON:
        core.generate_response(line)
    failed = []
    for q, must, must_not in EXAM:
        a = core.generate_response(q)
        if not check(a, must, must_not):
            failed.append((q, a))
    core.shutdown()
    assert not failed, "\n".join(f"{q} → {a}" for q, a in failed)


def test_definition_is_understood_not_stored_as_string():
    core = EchoCore()
    say = core.generate_response
    say("Собака это животное")
    say("Щенок это маленькая собака")
    assert core.awareness._has("щенок", "IS_A", "собака")           # щенок — это собака
    assert core.awareness._has("щенок", "HAS_PROPERTY", "маленький")  # и он маленький
    assert "Да" in say("Щенок животное?")
    core.shutdown()


def test_opposites_can_be_alike():
    """Противоположности различаются в одном, но бывают похожи: и горячее, и холодное может обжигать."""
    core = EchoCore()
    say = core.generate_response
    say("Холодный это противоположность горячего")
    say("Горячее может обжигать")
    noticed = say("Холодное может обжигать")
    assert "и холодное, и горячее может обжигать" in noticed and "крайност" in noticed, noticed
    say("Лёд холодный")
    a = say("Лёд может обжигать?")
    assert a.startswith("[ВЫВОД] Да") and "холодное может обжигать" in a, a
    sim = say("Чем похожи горячий и холодный?")
    assert "противоположности" in sim and "обжигать" in sim, sim
    assert "Нет" in say("Лёд горячий?")                  # но в своём признаке — по-прежнему противоположны
    core.shutdown()


if __name__ == "__main__":
    for t in (test_lesson_then_exam, test_definition_is_understood_not_stored_as_string, test_opposites_can_be_alike):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Эхо понимает слова, а не только собирает предложения ===")
