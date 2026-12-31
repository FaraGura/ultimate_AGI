"""Класс (ИИ-учитель) без LM Studio — подставной учитель. Проверяет то, что всплыло в настоящих уроках:
темы для трёхлетки, а не абстракции; просьбы учителя не становятся фактами; «может быть твёрдой» — возможный
признак; вопросы экзамена с «обязательно», «может ли», «синонимы?» понимаются.

Запуск из корня проекта:  python tests/test_teacher.py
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

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_teacher_"), "test_memory.db")

from echo_core.echo_core import EchoCore
from echo_core import teacher_session as ts


def test_lesson_hygiene_and_exam():
    core = EchoCore()
    s = ts.TeacherSession(core)
    # после базовых понятий — конкретный мир трёхлетки, а не «характеристика» или «скачок»
    for t in ts.BASE_TOPICS:
        core.db.execute("INSERT OR REPLACE INTO teacher_topics (topic, lessons, best_score, status, updated) "
                        "VALUES (?, 1, 1.0, 'mastered', 0)", (t,))
    assert s.pick_topic() in ts.TODDLER_TOPICS
    learned = s._teach_lines("Пожалуйста, назови что-то физическое — например, «стол».\n"
                             "Птица — это животное.\nПтица может летать.\nПингвин — это птица.\n"
                             "Пингвин не может летать.\nВещь может быть твёрдой.\nПрыжок и скачок — синонимы.", "птица")
    assert not any("назови" in x.lower() for x in learned), learned
    assert core.awareness._has("вещь", "CAN_BE", "твёрдый")
    assert not core.awareness._has("вещь", "CAN_DO", "быть твердой")
    assert s._exam_answer("Птица обязательно умеет летать?").startswith("Нет, не всегда")
    assert s._exam_answer("Может ли пингвин летать?").startswith("Нет")
    assert s._exam_answer("Вещь твёрдая?").startswith("Бывает")
    assert s._exam_answer("Прыжок и скачок — синонимы?").startswith("Да")
    core.shutdown()


if __name__ == "__main__":
    test_lesson_hygiene_and_exam()
    print("✅ test_lesson_hygiene_and_exam")
    print("\n=== Класс учит чисто, экзамен понимает вопросы ===")
