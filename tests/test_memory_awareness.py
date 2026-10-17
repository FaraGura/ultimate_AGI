"""Тест метапамяти и рассуждения: Эхо знает, что она знает, откуда, и делает выводы.

Запуск из корня проекта:  python tests/test_memory_awareness.py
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

TMP_DB = os.path.join(tempfile.mkdtemp(prefix="echo_aware_"), "test_memory.db")
memory_db.DATABASE_FILE = TMP_DB

from echo_core.echo_core import EchoCore


def session(lines):
    core = EchoCore()
    answers = [core.generate_response(line) for line in lines]
    core.shutdown()
    return answers


def test_inference_and_corrections():
    a = session([
        "Кит это млекопитающее", "Млекопитающие дышат воздухом", "Кит дышит воздухом?",
        "Птицы летают", "Пингвин это птица", "Пингвин не летает", "Воробей это птица",
        "Пингвин летает?", "Воробей летает?", "Кто умеет летать?",
        "Кит это рыба", "Нет, кит не рыба", "Кит рыба?", "Что такое кит?",
    ])
    assert a[2].startswith("[ВЫВОД] Да") and "млекопитающее" in a[2], a[2]
    assert "Нет" in a[7], a[7]                      # частное сильнее общего
    assert a[8].startswith(("[ВЫВОД] Да", "[ВЫВОД] Скорее да")), a[8]   # с оговоркой, если подумала
    listed = a[9].split(" Но ")[0]                  # после «Но …» — оговорка раздумья об исключениях
    assert "птицы" in listed and "воробей" in listed and "пингвин" not in listed, a[9]
    assert "раньше ты говорил" in a[10], a[10]      # противоречие замечено
    assert "исправила" in a[11], a[11]
    assert "Нет" in a[12], a[12]
    assert "не рыба" in a[13] and "млекопитающее" in a[13], a[13]


def test_memory_awareness_after_restart():
    session(["Огонь горячий"])
    a = session([
        "Что ты запомнила сегодня?",
        "Откуда ты знаешь, что огонь горячий?",
        "Откуда ты знаешь, что кит дышит воздухом?",
        "Что ты не знаешь про кита?",
        "Сколько ты знаешь?",
    ])
    assert "огонь — горячий" in a[0] and "Сегодня я запомнила" in a[0], a[0]
    assert "от тебя" in a[1] and "«Огонь горячий»" in a[1], a[1]
    assert "вывела это сама" in a[2], a[2]
    assert "Про кита я не знаю" in a[3], a[3]
    assert "выучила" in a[4], a[4]


def test_forward_question_not_hijacked():
    a = session(["Собака умеет плавать", "Что умеет собака?", "Доброе утро"])
    assert "плавать" in a[1], a[1]
    assert "запомнила" not in a[2] and "добрый" not in a[2], a[2]


def test_ai_teacher_is_remembered_as_source():
    core = EchoCore()
    core.set_teaching_mode(True)
    core.generate_response("Дельфин — это млекопитающее")
    core.set_teaching_mode(False)
    a = [core.generate_response(q) for q in (
        "Откуда ты знаешь, что дельфин млекопитающее?", "Да",
        "Откуда ты знаешь, что дельфин млекопитающее?", "Что ты запомнила сегодня?")]
    core.shutdown()
    assert "ИИ-учитель" in a[0], a[0]
    assert "подтвердил" in a[1], a[1]
    assert "ты подтвердил" in a[2], a[2]
    assert "дельфин" in a[3], a[3]


def test_review_cleans_junk_and_generalizes():
    core = EchoCore()
    core.causal.add_edge("собака", "[dul] я запомнила: кошка может плавать.", "enables", 1.0)
    assert core.review.clean_junk() >= 1
    for s in ("Волк это хищник", "Лиса это хищник", "Волк ест мясо", "Лиса ест мясо",
              "Волк умеет бегать", "Лиса умеет бегать", "Енот это хищник", "Енот не умеет бегать"):
        core.generate_response(s)
    q = core.generate_response("обобщения")
    yes = core.generate_response("да")
    after = core.generate_response("Рысь это хищник")
    infer = core.generate_response("Рысь ест мясо?")
    report = core.generate_response("проверка памяти")
    core.shutdown()
    assert "бегать" not in q, q                      # у енота исключение — не обобщаем
    assert "мясо" in q and "хищник" in q, q
    assert "общее правило" in yes, yes
    assert infer.startswith("[ВЫВОД] Да"), infer
    assert "dul" not in report.lower().replace("[память]", ""), report


def test_multiword_negation_and_question():
    core = EchoCore()
    core.set_teaching_mode(True)
    core.generate_response("Рыба — это водное млекопитающее")
    core.set_teaching_mode(False)
    fix = core.generate_response("Рыба это не водное млекопитающее")
    core.generate_response("Собака это животное")
    core.generate_response("Животное это живое существо")
    q = core.generate_response("Собака живое существо?")
    what = core.generate_response("Что такое рыба?")
    core.shutdown()
    assert "исправила" in fix, fix
    assert q.startswith("[ВЫВОД] Да"), q
    assert "— это водное млекопитающее" not in what, what


if __name__ == "__main__":
    for t in (test_inference_and_corrections, test_memory_awareness_after_restart, test_forward_question_not_hijacked,
              test_ai_teacher_is_remembered_as_source, test_review_cleans_junk_and_generalizes,
              test_multiword_negation_and_question):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Эхо знает, что она знает ===")
