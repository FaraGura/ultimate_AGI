"""Разговор как с человеком: несколько мыслей в одной реплике, ответ на мой вопрос
вместе с новым вопросом, узнавание собеседника после перерыва, «его» про только что
названное, причина настроения, связки вроде «ладно».

Запуск из корня проекта:  python tests/test_conversation.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_talk_"), "test_memory.db")

from echo_core.echo_core import EchoCore


def body(a: str) -> str:
    return a.split("]", 1)[1].strip() if a.startswith("[") else a


def test_like_a_person():
    core = EchoCore()
    core.generate_response("Меня зовут Сёма")
    core.db.execute("UPDATE persons SET last_seen=last_seen-20000")
    core.shutdown()
    for _ in range(2):                      # два перезапуска подряд — догадка не теряется
        EchoCore().shutdown()
    core = EchoCore()
    say = core.generate_response
    assert "Это ты, Сёма?" in say("Привет!")
    hi = say("Это я, Сёма. Как у тебя дела?")
    assert "Рада тебя слышать, Сёма" in hi and "А у тебя как?" in hi, hi      # и вопрос не потерялся
    fine = say("Нормально. Что ты сегодня узнала?")
    assert "тебе нормально" in fine and "Сегодня я" in fine and "связано с" not in fine, fine
    cat = say("У меня есть кот. Его зовут Барсик")
    assert "твоего кота зовут Барсик" in cat, cat
    assert "Твоего кота зовут Барсик" in say("Как зовут моего кота?")
    assert "Почему тебе грустно?" in say("Мне сегодня грустно")
    why = say("Потому что идёт дождь")
    assert body(why).startswith("Поняла: тебе грустно, потому что идёт дождь"), why
    assert "рада, что тебе лучше" in say("Мне уже лучше")
    # желания — её собственные (узнать, не ошибаться, отдохнуть), а не угождение собеседнику
    assert "чтобы тебе стало лучше" not in say("Чего ты сейчас хочешь?")
    say("У меня есть собака")
    assert "Как?" in say("Как зовут мою собаку?")
    assert "твою собаку зовут Шарик" in say("Шарик")
    say("Кошка умеет мяукать")
    mixed = say("Кот это кошка. Барсик умеет мяукать?")         # сначала усвоить, потом ответить
    assert "кот — это кошка" in mixed and "Да" in mixed and "кошка может мяукать" in mixed, mixed
    bye = say("Ладно, пока!")
    assert "До встречи" in bye and "ладн" not in bye.lower(), bye
    core.shutdown()


if __name__ == "__main__":
    test_like_a_person()
    print("✅ test_like_a_person")
    print("\n=== Эхо разговаривает как с человеком ===")
