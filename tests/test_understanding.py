"""Тест понимания: Эхо понимает смысл реплик, а не ищет слова в словаре.

Запуск из корня проекта:  python tests/test_understanding.py
Использует временную базу — рабочую unified_memory_v14.db не трогает.
"""
import os
import sys
import tempfile
import logging
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

memory_db.DATABASE_FILE = os.path.join(tempfile.mkdtemp(prefix="echo_und_"), "test_memory.db")

from echo_core.echo_core import EchoCore


def talk(core, *lines):
    return [core.generate_response(line) for line in lines]


def test_social_and_self():
    core = EchoCore()
    a = talk(core, "Привет, как дела?", "Расскажи о себе", "Спасибо!", "Доброе утро")
    assert a[0].startswith("[ПОНИМАНИЕ] Привет") and "А у тебя как?" in a[0], a[0]
    assert "дело связано" not in a[0]
    assert "искусственный разум" in a[1] and "умею" in a[1], a[1]
    assert "Пожалуйста" in a[2], a[2]
    assert a[3].startswith("[ПОНИМАНИЕ] Доброе утро"), a[3]
    core.shutdown()


def test_feelings_and_user_model():
    core = EchoCore()
    a = talk(core, "Я сегодня очень устал на работе", "Мне тоскливо", "неприятно", "Мне тоскливо",
             "Что ты знаешь обо мне?")
    assert "ты устал" in a[0] and "отдых" in a[0] and "на работе" in a[0] and "Почему" in a[0], a[0]
    assert "Это приятное состояние или неприятное?" in a[1], a[1]
    assert "неприятное состояние" in a[2], a[2]
    assert "Мне жаль" in a[3] and "тоскливо" in a[3], a[3]   # выученное чувство узнаётся сразу
    assert "тебе было" in a[4], a[4]
    core.shutdown()


def test_preferences_form_character():
    core = EchoCore()
    talk(core, "Собака это животное", "Собака дружелюбная", "Собака умеет плавать")
    a = talk(core, "Мне нравятся собаки", "Почему тебе нравятся собаки?", "Тебе нравятся собаки?",
             "Что ты знаешь обо мне?")
    assert "тоже" in a[0] and "дружелюбные" in a[0], a[0]
    assert "решила это сама" in a[1], a[1]
    assert "нравятся" in a[2] and "дружелюбные" in a[2], a[2]   # мнение устойчиво
    assert "Ты любишь собак" in a[3], a[3]
    core.shutdown()


def test_causes_and_predictions():
    core = EchoCore()
    a = talk(core, "Почему лёд тает?", "Что будет, если положить лёд на солнце?",
             "Почему снег белый?", "потому что от света", "Вода замерзает от холода", "Почему вода замерзает?")
    assert a[0].startswith("[ПОНИМАНИЕ] Лёд тает от тепла"), a[0]
    assert "Лёд будет таять" in a[1] and "солнце даёт тепло" in a[1], a[1]
    assert "Не знаю, почему" in a[2], a[2]
    assert "Поняла" in a[3], a[3]
    assert "Поняла причину" in a[4], a[4]
    assert "от холода" in a[5], a[5]
    core.shutdown()


def test_context_and_honest_fallback():
    core = EchoCore()
    talk(core, "Кошка это животное", "Кошка умеет мяукать")
    a = talk(core, "Что умеет кошка?", "А она умеет мяукать?", "Как у тебя дела?")
    assert "мяукать" in a[0], a[0]
    assert a[1].startswith("[ВЫВОД] Да"), a[1]          # «она» = кошка
    assert "связано с" not in a[2], a[2]
    core.shutdown()


def test_does_not_hijack_facts():
    core = EchoCore()
    a = talk(core, "Кит это млекопитающее", "Птица летает при помощи крыльев", "Кит млекопитающее?")
    assert a[0].startswith("[DUL] Поняла."), a[0]
    assert "причин" not in a[1], a[1]
    assert a[2].startswith("[ВЫВОД] Да"), a[2]
    core.shutdown()




def test_reflection_requires_epistemic_clause_not_just_thinking_verb():
    from echo_core.dialogue_layer.speech_act import SpeechActClassifier

    classifier = SpeechActClassifier()
    assert classifier.classify("Я думаю, что собака — животное") == "REFLECTION"
    assert classifier.classify("По-моему, собака — животное") == "REFLECTION"
    assert classifier.classify("Я думаю о собаке") == "UNKNOWN"
    assert classifier.classify("Я считаю деньги") == "UNKNOWN"
    assert classifier.classify("Мне кажется, это важно") == "REFLECTION"


def test_reflection_scope_does_not_suppress_later_sentences():
    core = EchoCore()
    core.generate_response("По-моему, кит — рыба. Собака — животное")

    # Вводное мнение относится к первому предложению, а не ко всему ходу.
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM learning_journal "
        "WHERE subject='кит' AND relation='IS_A' AND object='рыба' AND status='active'"
    )[0] == 0, "Мнение не должно становиться подтверждённым фактом"
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM learning_journal "
        "WHERE subject='собака' AND relation='IS_A' AND object='животное' AND status='active'"
    )[0] > 0, "Самостоятельное следующее предложение должно обрабатываться отдельно"
    core.shutdown()


def test_reflection_is_not_promoted_to_fact():
    core = EchoCore()
    core.generate_response("По-моему, кит — рыба")
    row = core.db.fetchone(
        "SELECT COUNT(*) FROM learning_journal "
        "WHERE subject='кит' AND relation='IS_A' AND object='рыба' AND status='active'"
    )
    assert row[0] == 0, "Предположение не должно становиться подтверждённым фактом"

    # Но само мнение должно остаться в эпизодической памяти.
    core.episodic.flush()
    episode = core.db.fetchone(
        "SELECT COUNT(*) FROM episodic_log WHERE user_text LIKE ?",
        ("%По-моему, кит — рыба%",)
    )
    assert episode[0] > 0, "Мнение нельзя терять: оно остаётся опытом диалога"

    # И оно не должно маскироваться под наблюдение о реальном личном опыте.
    observation = core.db.fetchone(
        "SELECT COUNT(*) FROM observations WHERE relation_type='personal_experience' "
        "AND context LIKE ?",
        ("%По-моему, кит — рыба%",)
    )
    assert observation[0] == 0, "Мнение не должно попадать в индукцию как личный опыт"
    core.shutdown()

def test_concrete_events_are_recorded_but_reflections_are_not_events():
    core = EchoCore()
    core.generate_response("Вчера моя кошка разбила чашку")
    event_count = core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_text=?",
        ("Вчера моя кошка разбила чашку",)
    )[0]
    assert event_count == 1, "Конкретное событие должно попасть в событийную память"

    core.generate_response("По-моему, вчера моя кошка разбила чашку")
    reflection_count = core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_text=?",
        ("По-моему, вчера моя кошка разбила чашку",)
    )[0]
    assert reflection_count == 0, "Предположение не должно записываться как пережитое событие"

    core.generate_response("Завтра моя кошка разобьёт чашку")
    future_count = core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_text=?",
        ("Завтра моя кошка разобьёт чашку",)
    )[0]
    assert future_count == 0, "Будущее событие не должно записываться как уже произошедшее"

    core.generate_response("Если кошка разобьёт чашку, я расстроюсь")
    conditional_count = core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_text=?",
        ("Если кошка разобьёт чашку, я расстроюсь",)
    )[0]
    assert conditional_count == 0, "Условный сценарий не должен попадать в память пережитых событий"
    core.shutdown()


def test_pending_teaching_does_not_consume_unrelated_turn():
    core = EchoCore()
    core.generate_response("Что такое ксенофит?")
    assert core.dialogue_controller.pending_teach.is_active()

    unrelated = core.generate_response("Вчера я купил новый чайник")
    assert "ксенофит" not in unrelated.lower(), unrelated
    assert core.dialogue_controller.pending_teach.is_active(), "Посторонняя реплика не должна закрывать ожидание"

    explanation = core.generate_response("Ксенофит — это растение")
    assert "ксенофит" in explanation.lower(), explanation
    assert not core.dialogue_controller.pending_teach.is_active()
    core.shutdown()

    # Короткий ответ-фрагмент должен связываться с вопросом через указательное местоимение.
    core = EchoCore()
    core.generate_response("Что такое ксенофит?")
    fragment = core.generate_response("Это растение")
    assert "ксенофит" in fragment.lower(), fragment
    assert not core.dialogue_controller.pending_teach.is_active()
    core.shutdown()


def test_event_consolidation_uses_independent_user_days_and_keeps_actor():
    core = EchoCore()
    learned = []
    core._learn_fact = lambda subject, relation, obj, **kwargs: (
        learned.append((subject, relation, obj, kwargs)) or {"source": subject}
    )
    rows = [
        ("твоя кошка", "разбить", "чашка", "2026-12-01", "Вчера моя кошка разбила чашку"),
        ("твоя кошка", "разбить", "чашка", "2026-12-02", "Сегодня моя кошка разбила чашку"),
        ("твоя кошка", "разбить", "чашка", "2026-12-03", "На днях моя кошка разбила чашку"),
    ]
    for actor, action, obj, day, source in rows:
        core.db.execute(
            "INSERT INTO events (actor, action, object, day, source_text, about_user, perspective, created) "
            "VALUES (?,?,?,?,?,1,'associated',?)",
            (actor, action, obj, day, source, time.time())
        )
    # Похожая запись из чужого рассказа не должна поглощаться личной консолидацией.
    core.db.execute(
        "INSERT INTO events (actor, action, object, day, source_text, about_user, perspective, created) "
        "VALUES (?,?,?,?,?,0,'third_person',?)",
        ("твоя кошка", "разбить", "чашка", "2026-12-04", "Кто-то рассказал о кошке", time.time())
    )
    result = core.levels.consolidate()
    assert result["generalized"] == 1, result
    assert learned and learned[0][0] == "твоя кошка", learned
    assert learned[0][1] == "CAN_DO", learned
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE consolidated=1 AND about_user=1"
    )[0] == 3
    assert core.db.fetchone(
        "SELECT consolidated FROM events WHERE source_text='Кто-то рассказал о кошке'"
    )[0] == 0, "Чужой рассказ нельзя помечать как личное обобщённое событие"
    core.shutdown()

    # Три повтора за один день — не три независимых случая.
    core = EchoCore()
    learned = []
    core._learn_fact = lambda *args, **kwargs: (learned.append(args) or {"source": args[0]})
    for i in range(3):
        core.db.execute(
            "INSERT INTO events (actor, action, object, day, source_text, about_user, perspective, created) "
            "VALUES (?,?,?,?,?,1,'associated',?)",
            ("твоя кошка", "разбить", "чашка", "2026-12-04", f"повтор {i}", time.time())
        )
    core.levels.consolidate()
    assert not learned, "Повторы одного дня не должны создавать закономерность"
    core.shutdown()

    # Чужие истории остаются опытом, но не становятся знаниями о пользователе.
    core = EchoCore()
    learned = []
    core._learn_fact = lambda *args, **kwargs: (learned.append(args) or {"source": args[0]})
    for i, day in enumerate(("2026-12-01", "2026-12-02", "2026-12-03")):
        core.db.execute(
            "INSERT INTO events (actor, action, object, day, source_text, about_user, perspective, created) "
            "VALUES (?,?,?,?,?,0,'third_person',?)",
            ("кошка", "разбить", "чашка", day, f"чужая история {i}", time.time())
        )
    core.levels.consolidate()
    assert not learned, "Чужие истории не должны автоматически становиться личными знаниями"
    core.shutdown()


def test_event_statement_uses_shared_handler_and_insert_id():
    core = EchoCore()
    calls = []
    core.understanding.remember_event = lambda ev: (calls.append(ev) or "shared-handler")
    response = core.understanding._episode_statement("Вчера моя кошка разбила чашку")
    assert response == "shared-handler"
    assert len(calls) == 1, "Событие должно проходить через единую точку обработки"
    core.shutdown()

    core = EchoCore()
    ev = core.levels.parse_event("Вчера моя кошка разбила чашку")
    event_id = core.levels.remember_event(ev)
    row = core.db.fetchone("SELECT id FROM events WHERE source_text=? ORDER BY id DESC LIMIT 1",
                           (ev["text"],))
    assert row and event_id == row[0], "remember_event должен возвращать ID именно своей вставки"
    core.shutdown()


def test_event_recording_is_idempotent_within_one_dialogue_turn():
    core = EchoCore()
    ev = core.levels.parse_event("Вчера моя кошка разбила чашку")
    core._current_turn_id = "test-turn-1"
    first = core.levels.remember_event(ev)
    second = core.levels.remember_event(ev)
    assert first == second, "Повторная обработка одного хода должна вернуть тот же эпизод"
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_turn_id='test-turn-1'"
    )[0] == 1

    # Повторный рассказ в другом ходе сохраняется отдельно как новое упоминание.
    core._current_turn_id = "test-turn-2"
    third = core.levels.remember_event(ev)
    assert third != first
    assert core.db.fetchone(
        "SELECT COUNT(*) FROM events WHERE source_text=?",
        (ev["text"],)
    )[0] == 2, "Нельзя терять отдельные рассказы, пока их тождество не установлено"

    mentions = core.db.fetchall(
        "SELECT source_turn_id, source_text, reported_at, event_day, resolution_status "
        "FROM event_mentions ORDER BY id"
    )
    assert len(mentions) == 2, "Каждый отдельный рассказ должен иметь собственную запись-упоминание"
    assert [row[0] for row in mentions] == ["test-turn-1", "test-turn-2"]
    assert all(row[1] == ev["text"] and row[2] for row in mentions)
    assert all(row[3] == ev["day"] for row in mentions)
    assert all(row[4] == "unresolved" for row in mentions), "Пока нет надёжного сопоставления, связь не разрешена"
    core.shutdown()


def test_event_time_and_perspective_are_not_conflated():
    core = EchoCore()
    direct = core.levels.parse_event("Я купил новый чайник")
    assert direct is not None, "Прошедшее событие от первого лица должно распознаваться"
    assert direct["day"] == "", "Неизвестная дата события не должна подменяться сегодняшней"
    assert direct["perspective"] == "first_person", direct

    # Время суток и широкие интервалы не являются точной календарной датой.
    for phrase in ("Утром я купил чайник", "Недавно я купил чайник",
                   "На прошлой неделе я купил чайник", "В прошлом году я купил чайник"):
        vague = core.levels.parse_event(phrase)
        assert vague is not None, phrase
        assert vague["day"] == "", f"Нельзя придумывать точный день для: {phrase}"

    # Точные относительные даты по-прежнему вычисляются.
    yesterday = core.levels.parse_event("Вчера я купил чайник")
    assert yesterday is not None and yesterday["day"], yesterday

    associated = core.levels.parse_event("Вчера моя кошка разбила чашку")
    assert associated is not None
    assert associated["perspective"] == "associated", associated
    assert associated["about_user"] == 1

    third_party = core.levels.parse_event("Вчера кошка разбила чашку")
    assert third_party is not None
    assert third_party["perspective"] == "third_person", third_party
    assert third_party["about_user"] == 0
    core.shutdown()


def test_sleep_phase_invokes_event_consolidation():
    core = EchoCore()
    calls = []
    core.levels.consolidate = lambda: (calls.append(True) or {"generalized": 0, "faded": 0})
    core.run_sleep_phase()
    assert calls, "Фаза сна должна запускать консолидацию событийной памяти"
    core.shutdown()


if __name__ == "__main__":
    for t in (test_social_and_self, test_feelings_and_user_model, test_preferences_form_character,
              test_causes_and_predictions, test_context_and_honest_fallback, test_does_not_hijack_facts,
              test_reflection_requires_epistemic_clause_not_just_thinking_verb,
              test_reflection_scope_does_not_suppress_later_sentences,
              test_reflection_is_not_promoted_to_fact,
              test_concrete_events_are_recorded_but_reflections_are_not_events,
              test_pending_teaching_does_not_consume_unrelated_turn,
              test_event_consolidation_uses_independent_user_days_and_keeps_actor,
              test_sleep_phase_invokes_event_consolidation,
              test_event_statement_uses_shared_handler_and_insert_id,
              test_event_recording_is_idempotent_within_one_dialogue_turn,
              test_event_time_and_perspective_are_not_conflated):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Эхо понимает, а не ищет слова ===")
