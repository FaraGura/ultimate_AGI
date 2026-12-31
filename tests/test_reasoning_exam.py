"""Экзамен на логику, обучаемость, понимание и находчивость.

Запуск из корня проекта:  python tests/test_reasoning_exam.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_exam_"), "test_memory.db")

from echo_core.echo_core import EchoCore


def new_core():
    core = EchoCore()
    for t in ("mind_reliability", "mind_actions", "mind_person"):
        core.db.execute(f"DELETE FROM {t}")
    return core


def test_logic_syllogisms_without_copula():
    core = new_core()
    say = core.generate_response
    assert "человек — смертный" in say("Все люди смертны")
    assert "сократ — это человек" in say("Сократ человек")
    a = say("Сократ смертен?")
    assert "Да" in a and "сократ — это человек, а человек — смертный" in a, a
    say("Лев хищник")
    say("Хищники охотятся")
    assert "Да" in say("Лев охотится?")
    core.shutdown()


def test_logic_condition_fulfilled():
    core = new_core()
    say = core.generate_response
    say("Если идёт дождь, то земля мокрая")
    now = say("Идёт дождь")
    assert "Значит, земля мокрая" in now, now
    wet = say("Земля мокрая?")
    assert wet.startswith("[ПОНИМАНИЕ] Да") and "идёт дождь" in wet, wet
    core.shutdown()


def test_material_gives_properties():
    core = new_core()
    say = core.generate_response
    assert "сделан из стекла" in say("Стакан из стекла")
    say("Стекло хрупкое")
    a = say("Стакан хрупкий?")
    assert "Да" in a and "стакан сделан из стекла, а стекло — хрупкое" in a, a
    core.shutdown()


def test_questions_with_a_gap():
    core = new_core()
    say = core.generate_response
    say("Зебра это животное")
    say("У зебры есть полоски")
    assert "полоск" in say("Что есть у зебры?")
    say("Зебры едят траву")
    assert "траву" in say("Что едят зебры?")
    say("Рыбы живут в воде")
    say("Акула это рыба")
    where = say("Где живёт акула?")
    assert "в воде" in where and "акула — это рыба" in where, where
    say("Кит это млекопитающее")
    diff = say("Чем кит отличается от акулы?")
    assert "млекопитающее" in diff and "рыба" in diff, diff
    assert "Не знаю, чем" in say("Чем можно резать хлеб?")
    say("Нож нужен, чтобы резать")
    assert "Ножом" in say("Чем можно резать хлеб?")
    core.shutdown()


def test_understanding_pets_places_episodes():
    core = new_core()
    say = core.generate_response
    say("Меня зовут Сёма")
    say("У меня есть собака")
    assert "твою собаку зовут Бобик" in say("Её зовут Бобик")
    assert "Твою собаку зовут Бобик" in say("Как зовут мою собаку?")
    say("Бобик любит играть")
    who = say("Кто такой Бобик?")
    assert "твоя собака" in who and "играть" in who, who
    assert "Иркутске" in say("Я живу в Иркутске")
    assert "Ты живёшь в Иркутске" in say("Где я живу?")
    say("Вчера я ходил в лес")
    assert "в лес" in say("Где я был вчера?")
    assert "Меня зовут Эхо" in say("Как тебя зовут?")
    core.shutdown()


def test_resourcefulness_guesses_and_learns_from_answer():
    core = new_core()
    say = core.generate_response
    for line in ["Кит это млекопитающее", "Млекопитающее это животное", "Рыба это животное", "Акула это рыба",
                 "Хищник это животное", "Лев это млекопитающее", "Лев это хищник", "Кошка это млекопитающее"]:
        say(line)
    # млекопитающее и хищник пересекаются (лев — и то, и другое): тут гадать «нет» нельзя
    assert "Думаю, нет" not in say("Кошка хищник?")
    g = say("Кит рыба?")
    assert "Думаю, нет" in g and "поправь" in g, g
    agree = say("Нет")                        # «нет» на моё «нет» — согласие, а не поправка
    assert "рассудила верно" in agree and "кит — не рыба" in agree, agree
    assert "Нет: кит — не рыба" in say("Кит рыба?")
    for line in ["Гнурх это зверь", "Волк это зверь", "Волк ест мясо"]:
        say(line)
    sim = say("Как ты думаешь, гнурх ест мясо?")
    assert "Может быть, да" in sim and "волк" in sim and sim.count("Но ") == 1, sim
    say("Мне холодно")
    advice = say("Что мне делать?")
    assert "помогает тепло" in advice, advice
    core.shutdown()


if __name__ == "__main__":
    for t in (test_logic_syllogisms_without_copula, test_logic_condition_fulfilled, test_material_gives_properties,
              test_questions_with_a_gap, test_understanding_pets_places_episodes,
              test_resourcefulness_guesses_and_learns_from_answer):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Логика, обучаемость, понимание и находчивость ===")
