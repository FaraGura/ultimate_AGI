"""Экзамен трёхлетки: самосознание и понимание собеседника.

Ребёнок трёх лет (и собака) плохо говорит, но понимает:
  * что он сейчас делает, чего хочет, как себя чувствует, что с ним было;
  * что он был и раньше (спал — проснулся);
  * чего от него хотят: спрашивают, просят, хвалят, запрещают;
  * «нельзя» — правило, у которого бывает причина.

Запуск из корня проекта:  python tests/test_self_awareness.py
Использует временную базу — рабочую unified_memory_v14.db не трогает.
"""
import os
import sys
import tempfile
import time
import logging

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_self_"), "test_memory.db")

from echo_core.echo_core import EchoCore
from mind.self_model import ALIVE_KEY


def new_core():
    core = EchoCore()
    for t in ("mind_reliability", "mind_actions", "mind_person"):
        core.db.execute(f"DELETE FROM {t}")
    return core


def body(reply: str) -> str:
    return reply.split("]", 1)[1].strip() if reply.startswith("[") else reply


def test_knows_what_it_is_doing_and_thinking():
    core = new_core()
    say = core.generate_response
    say("Меня зовут Сёма")
    say("Кошка это животное")
    now = say("Что ты сейчас делаешь?")
    assert "Разговариваю с тобой, Сёма" in now and "о кошке" in now, now
    for line in ["Птицы летают", "Страус это птица", "Пингвин это птица", "Пингвин не летает"]:
        say(line)
    assert "Скорее да" in say("Страус летает?")
    think = say("О чём ты думаешь?")
    assert "страус может летать" in think and "не до конца уверена" in think, think
    # ответ о себе — не действие, о котором спрашивают «почему ты так ответила»
    why = say("Почему ты так ответила?")
    assert "Страус летает?" in why, why
    core.shutdown()


def test_wants_from_own_state():
    core = new_core()
    say = core.generate_response
    say("Что такое кракозябра?")                  # не знаю → хочу узнать
    want = say("Чего ты хочешь?")
    assert want.startswith("[ПОНИМАНИЕ] Сейчас больше всего хочу") and "узнать" in want, want
    core.understanding.affect.energy = 0.2
    sleepy = say("Ты хочешь спать?")
    assert body(sleepy).startswith("Да, хочу: я устала"), sleepy
    core.understanding.affect.energy = 0.9
    assert body(say("Ты хочешь спать?")).startswith("Нет, я не устала")
    assert "отдохнуть" not in say("Что ты хочешь?")
    core.shutdown()


def test_autobiography_of_the_day():
    core = new_core()
    say = core.generate_response
    say("Меня зовут Сёма")
    say("Ёж это животное")
    say("Ёж колючий")
    day = say("Что ты сегодня узнала?")
    assert "Сегодня я узнала" in day and "ёж" in day, day
    full = say("Что ты делала сегодня?")
    assert "разговаривала с тобой" in full and "реплик" in full, full
    assert "ничего не было" in say("Что с тобой было вчера?")
    core.shutdown()


def test_continuity_sleep_and_wake():
    core = new_core()
    say = core.generate_response
    assert "Нет, я не спала" in say("Ты спала?") or "впервые" in say("Ты спала?")
    core.shutdown()
    # как будто меня выключили 5 часов назад
    core2 = EchoCore()
    then = time.time() - 5 * 3600
    core2.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                     (ALIVE_KEY, f"{then - 600}|{then}"))
    core2.shutdown()
    core3 = EchoCore()
    slept = core3.generate_response("Ты спала?")
    assert "Да, спала 5 часов" in slept and "осталось при мне" in slept, slept
    assert "Я спала 5 часов" in core3.generate_response("Сколько ты спала?")
    core3.shutdown()


def test_reads_speaker_intentions():
    core = new_core()
    say = core.generate_response
    say("Меня зовут Сёма")
    say("Кит это млекопитающее")
    say("Кит млекопитающее?")
    why = say("Зачем я это спросил?")
    assert "узнать, так ли это" in why and "сам меня этому учил" in why, why
    said = say("Что я сказал?")
    assert "Зачем я это спросил?" in said, said            # предыдущая реплика, не текущая
    say("Привет")
    assert "поздороваться" in say("Зачем я это сказал?")
    req = say("Принеси мне мяч")
    assert "не могу принести мяч" in req and "чтобы я принесла тебе мяч" in req, req
    assert "чтобы я принесла тебе мяч" in say("Чего я хочу?")
    talk = say("О чём мы говорили?")
    assert "кита" in talk and "сёму" not in talk.lower(), talk
    core.shutdown()


def test_prohibition_with_reason():
    core = new_core()
    say = core.generate_response
    no = say("Нельзя трогать огонь")
    assert "трогать огонь нельзя" in no and "почему" in no.lower(), no
    assert "потому что он горячий" in say("Он горячий")
    ask = say("Можно трогать огонь?")
    assert body(ask).startswith("Нет, трогать огонь нельзя: он горячий"), ask
    say("Можно гладить кошку")
    assert body(say("Можно гладить кошку?")).startswith("Да, гладить кошку можно")
    assert "Не знаю, можно ли" in say("Можно есть снег?")
    # «не трогай провода» — тоже запрет; на вопрос «почему?» другой запрет — не ответ
    say("Не трогай провода")
    reply = say("Нельзя бить собаку")
    assert "бить собаку нельзя" in reply and "провод" not in reply, reply
    core.shutdown()


def test_unknown_question_word_not_poisoning_memory():
    """Служебные слова («сейчас», «вчера») не спрашиваются как незнакомые, и следующая реплика
    не записывается как их «объяснение»."""
    core = new_core()
    say = core.generate_response
    a = say("Что сейчас на улице?")
    assert "что значит «сейчас»" not in a, a
    say("Что такое кракозябра?")
    b = say("Мне грустно")                                  # это не объяснение слова
    assert "запомнила: «" not in b, b
    core.shutdown()


if __name__ == "__main__":
    for t in (test_knows_what_it_is_doing_and_thinking, test_wants_from_own_state, test_autobiography_of_the_day,
              test_continuity_sleep_and_wake, test_reads_speaker_intentions, test_prohibition_with_reason,
              test_unknown_question_word_not_poisoning_memory):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Экзамен трёхлетки: себя знает, собеседника понимает, «нельзя» понимает ===")
