"""Тест разума (папка mind/): понимание своих действий, оценка последствий,
раздумье, решения и план объяснения.

Запуск из корня проекта:  python tests/test_mind.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_mind_"), "test_memory.db")

from echo_core.echo_core import EchoCore
from mind.consequences import Reliability, decide
from mind.actions import Action

BIRDS = ["Птицы летают", "Пингвин это птица", "Пингвин не летает", "Страус это птица", "Воробей это птица"]


def new_core():
    core = EchoCore()
    core.db.execute("DELETE FROM mind_reliability")
    core.db.execute("DELETE FROM mind_actions")
    core.db.execute("DELETE FROM mind_person")
    return core


def close(core):
    core.shutdown()


def test_knows_what_why_how():
    core = new_core()
    say = core.generate_response
    for line in ["Меня зовут Сёма", "Кит это млекопитающее", "Млекопитающие дышат воздухом"]:
        say(line)
    assert say("Кит дышит воздухом?").startswith("[ВЫВОД] Да")
    how = say("Как ты это поняла?")
    assert "по цепочке" in how and "кит — это млекопитающее" in how, how
    why = say("Зачем ты это сказала?")
    assert "Ты спросил" in why, why
    what = say("Что ты сделала?")
    assert "ответила на твой вопрос" in what and "кит" in what, what
    reason = say("Почему ты так ответила?")
    assert "Кит дышит воздухом?" in reason and "надёжен" in reason, reason   # то же действие, не вопрос о нём
    close(core)


def test_decision_depends_on_reliability_and_energy():
    core = new_core()
    rel = core.mind.rel
    fresh = decide(rel, "inheritance", 1.0)
    assert fresh["mode"] == "deliberate", fresh            # новый способ — лучше подумать
    rel.update("inheritance", "fast", True, 40)
    trusted = decide(rel, "inheritance", 1.0)
    assert trusted["mode"] == "fast", trusted              # проверенный способ — можно сразу
    rel.update("inheritance", "fast", False, 6)
    mid = decide(rel, "inheritance", 1.0)
    tired = decide(rel, "inheritance", 0.0)
    assert mid["mode"] == "deliberate" and tired["mode"] == "fast", (mid, tired)   # уставшей думать дороже
    close(core)


def test_inner_dialogue_and_learning_from_consequences():
    core = new_core()
    say = core.generate_response
    for line in BIRDS:
        say(line)
    a = say("Страус летает?")                              # способ новый → подумала
    assert "Скорее да" in a and "пингвин не может летать" in a, a
    think = say("Ты подумала?")
    assert think.startswith("[ПОНИМАНИЕ] Да") and "исключений" in think, think
    fixed = say("Страус не летает")                       # поправка — обратное утверждение
    assert "сомневалась" in fixed and "страус не может летать" in fixed, fixed
    ok, bad = core.mind.rel.stats("inheritance", "fast")
    assert bad >= 1, (ok, bad)                            # способ «по категории» подвёл
    d_ok, _ = core.mind.rel.stats("inheritance", "deliberate")
    assert d_ok > 0                                       # а раздумье заметило риск
    assert "Нет" in say("Страус летает?")
    # подтверждение вывода делает его проверенным знанием
    assert "Скорее да" in say("Воробей летает?")
    yes = say("Правильно")
    assert "рассудила верно" in yes and "воробей может летать" in yes, yes
    assert not say("Воробей летает?").startswith("[ВЫВОД] Скорее")
    close(core)


def test_fast_answer_and_checking_on_doubt():
    core = new_core()
    say = core.generate_response
    for line in BIRDS:
        say(line)
    say("Ворона это птица")
    core.mind.rel.update("inheritance", "fast", True, 40)   # способ много раз не подводил
    a = say("Ворона летает?")
    assert a.startswith("[ВЫВОД] Да") and "пингвин" not in a, a       # ответила сразу
    assert "Нет, ответила сразу" in say("Ты подумала?")
    sure = say("Ты уверена?")                             # сомнение собеседника — повод подумать
    assert "Сейчас проверила себя" in sure and "пингвин" in sure, sure
    no = say("Нет")
    assert "ошиблась" in no or "сомневалась" in no, no
    _, bad = core.mind.rel.stats("inheritance", "deliberate")
    _, bad_fast = core.mind.rel.stats("inheritance", "fast")
    assert bad + bad_fast >= 1
    close(core)


def test_explanation_plan():
    core = new_core()
    say = core.generate_response
    for line in ["Кошка это животное", "Кошка пушистая", "Кошка ласковая", "Кошка умеет мяукать",
                 "Кошка умеет лазить", "Собака это животное", "Собака ласковая", "Сиамская кошка это кошка"]:
        say(line)
    chunk = core.mind.planner.chunk()
    first = say("Расскажи про кошку")
    assert "по порядку" in first and "Кошка — животное" in first and "Дальше" in first, first
    assert "пушистая" in say("Понятно")
    simpler = say("Не понял")
    assert simpler.startswith("[ПОНИМАНИЕ] Скажу проще"), simpler
    assert core.mind.planner.chunk() == chunk - 1          # этому собеседнику — порции меньше
    analogy = say("Не понял")
    assert "как и собака" in analogy, analogy
    purpose = say("Зачем ты так делаешь?")
    assert "по частям" in purpose, purpose
    nxt = say("Дальше")
    assert "может мяукать" in nxt or "может лазить" in nxt, nxt
    say("Дальше")
    end = say("Дальше")
    assert "Всё понятно?" in end or "Хорошо" in end, end
    close(core)


def test_short_topic_said_at_once():
    core = new_core()
    say = core.generate_response
    say("Ёж это животное")
    say("Ёж колючий")
    a = say("Расскажи про ежа")
    assert "по порядку" not in a and "колючий" in a, a     # знаний мало — план не нужен
    close(core)


def test_replayed_turn_reuses_mind_action_and_speech_samples():
    core = new_core()
    turn_id = "mind-retry-regression"
    first = Action(user_text="Кошка это животное", turn_id=turn_id)
    first_id = core.mind.log.save(first)
    retry = Action(user_text="Кошка это животное", turn_id=turn_id)
    retry_id = core.mind.log.save(retry)
    assert first_id == retry_id
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM mind_actions WHERE turn_id=?", (turn_id,)
    )[0] == 1

    learner = core.mind.expression_learning
    first_sample = learner.record_text(
        "Кошка это животное", "user", author="tester", action_id=first_id
    )
    retry_sample = learner.record_text(
        "Кошка это животное", "user", author="tester", action_id=retry_id
    )
    assert first_sample == retry_sample
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM speech_realizations WHERE action_id=? AND source='user'",
        (first_id,),
    )[0] == 1
    close(core)


if __name__ == "__main__":
    for t in (test_knows_what_why_how, test_decision_depends_on_reliability_and_energy,
              test_inner_dialogue_and_learning_from_consequences, test_fast_answer_and_checking_on_doubt,
              test_explanation_plan, test_short_topic_said_at_once,
              test_replayed_turn_reuses_mind_action_and_speech_samples):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Эхо понимает свои действия, думает о последствиях и планирует ===")
