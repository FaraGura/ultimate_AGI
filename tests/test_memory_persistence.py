"""Регрессионный тест: память между сессиями и обучаемость из чата.

Запуск из корня проекта:  python tests/test_memory_persistence.py
Использует временную базу — рабочую unified_memory_v14.db не трогает.
"""
import os
import sys
import tempfile
import logging
import threading
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
logging.disable(logging.WARNING)

import memory.memory_db as memory_db

TMP_DB = os.path.join(tempfile.mkdtemp(prefix="echo_test_"), "test_memory.db")
memory_db.DATABASE_FILE = TMP_DB

from echo_core.echo_core import EchoCore
from echo_core.episodic_memory import EpisodicMemory
from main import AssistantGUI


def session(lines):
    core = EchoCore()
    answers = [core.generate_response(line) for line in lines]
    core.shutdown()
    return answers


def test_memory_survives_restart():
    session([
        "Меня зовут Игорь",
        "Марс это планета",
        "Тебя зовут Лира", "Да",
        "Что такое квазар?", "Квазар это ядро галактики",
        "научи: птица - летать",
    ])
    a = session([
        "Что такое марс?", "Как тебя зовут?", "Как меня зовут?",
        "Что такое квазар?", "Что может птица?", "Что ты помнишь про галактики?",
    ])
    assert "планета" in a[0], a[0]
    assert "Лира" in a[1], a[1]
    assert "Игорь" in a[2], a[2]
    assert "ядро галактики" in a[3], a[3]
    assert "летать" in a[4], a[4]
    assert "Квазар это ядро галактики" in a[5], a[5]



def test_markdown_facts_survive_restart():
    session(["""Яблоко — это фрукт.

**Свойства:**
* Сладкое и сочное.
- Красное.
1. Может быть съедено.
* Служит для питания.
***"""])
    core = EchoCore()
    result = core.memory.query("яблоко", query_type="fact") or {}
    facts = {
        (f.get("source"), f.get("relation"), f.get("target")): set(
            (f.get("store") or "").split("+")
        )
        for f in result.get("facts", [])
        if f.get("source") == "яблоко"
    }
    core.shutdown()
    expected = {
        ("яблоко", "IS_A", "фрукт"),
        ("яблоко", "HAS_PROPERTY", "сладкое и сочное"),
        ("яблоко", "HAS_PROPERTY", "красное"),
        ("яблоко", "CAN_DO", "может быть съедено"),
        ("яблоко", "CAN_DO", "служит для питания"),
    }
    assert expected.issubset(set(facts)), facts
    for fact in expected:
        assert {"causal_edges", "graph_edges"}.issubset(facts[fact]), (fact, facts[fact])



def test_replayed_fact_in_same_turn_counts_once():
    core = EchoCore()
    core._current_turn_id = "stable-test-turn"
    core._current_user_text = "Кедр это дерево"
    core._learn_fact("Кедр", "IS_A", "дерево", method="user")
    core._learn_fact("Кедр", "IS_A", "дерево", method="user")
    row = core.db.fetchone(
        "SELECT evidence_count FROM causal_edges "
        "WHERE source_concept='кедр' AND target_concept='дерево' AND relation_type='IS_A'"
    )
    recorded = core.db.fetchone(
        "SELECT COUNT(*) FROM turn_fact_evidence WHERE turn_id='stable-test-turn'"
    )
    core.shutdown()
    assert row and row[0] == 1, row
    assert recorded and recorded[0] == 1, recorded



def test_replayed_fact_does_not_repeat_learning_fatigue():
    core = EchoCore()
    core._current_turn_id = "stable-fatigue-turn"
    core._current_user_text = "Кедр это дерево"
    fatigue_events = []
    core.understanding.on_learned = lambda method: fatigue_events.append(method)
    core._learn_fact("Кедр", "IS_A", "дерево", method="user")
    core._learn_fact("Кедр", "IS_A", "дерево", method="user")
    core.shutdown()
    assert fatigue_events == ["user"], fatigue_events


def test_replayed_temporal_occurrence_counts_once():
    core = EchoCore()
    for _ in range(2):
        core.time_sense.record_occurrence(
            subject="echo", action="dialogue_turn", object="STATEMENT",
            source="internal_dialogue", status="observed",
            source_text="episode:stable", event_id="stable-episode:echo",
        )
    row = core.db.fetchone(
        "SELECT COUNT(*) FROM temporal_occurrences WHERE event_id='stable-episode:echo'"
    )
    core.shutdown()
    assert row and row[0] == 1, row


def test_replayed_frame_side_effects_count_once():
    core = EchoCore()
    turn_id = "stable-frame-turn"
    core._current_turn_id = turn_id
    core.conceptual.extract_event_frame = lambda _text: {
        "actor": "user", "action": "walk", "object": "park"
    }
    for _ in range(2):
        core._extract_and_link_frame("Я гуляю в парке", act="STATEMENT")
    edge = core.db.fetchone(
        "SELECT evidence_count FROM causal_edges "
        "WHERE source_concept='user' AND target_concept='park' "
        "AND relation_type='personal_experience'"
    )
    observations = core.db.fetchone(
        "SELECT COUNT(*) FROM observations WHERE turn_id=? "
        "AND concept_a='user' AND concept_b='park' "
        "AND relation_type='personal_experience'",
        (turn_id,),
    )[0]
    occurrences = core.db.fetchone(
        "SELECT COUNT(*) FROM temporal_occurrences "
        "WHERE event_id=?",
        (f"{turn_id}:reported_occurrence",),
    )[0]
    core.shutdown()
    assert edge and edge[0] == 1, edge
    assert observations == 1, observations
    assert occurrences == 1, occurrences


def test_self_state_snapshot_is_idempotent_per_episode():
    core = EchoCore()
    episode_id = "stable-self-state-episode"
    for _ in range(2):
        core.self_model.record_self_state_observation(
            source="dialogue_episode", episode_id=episode_id, force_boundary=True
        )
    rows = [
        item for item in core.self_model._data.get("self_state_history", [])
        if str(item.get("episode_id") or "") == episode_id
    ]
    core.shutdown()
    assert len(rows) == 1, rows


def test_replayed_temporal_events_and_observations_count_once():
    core = EchoCore()
    for _ in range(2):
        core.time_sense.record_event(
            "Пользователь сообщил о событии", source="user_statement",
            event_id="stable-event-turn",
        )
        core.time_sense.record_observation(
            subject="солнце", predicate="APPEARS", value="яркое",
            source="user_statement", source_text="Солнце яркое",
            event_id="stable-observation-turn",
        )
    event_count = core.db.fetchone(
        "SELECT COUNT(*) FROM temporal_events WHERE event_id='stable-event-turn'"
    )[0]
    observation_count = core.db.fetchone(
        "SELECT COUNT(*) FROM temporal_observations WHERE event_id='stable-observation-turn'"
    )[0]
    core.shutdown()
    assert event_count == 1, event_count
    assert observation_count == 1, observation_count


def test_shadow_observation_retry_replaces_error_without_duplicate():
    core = EchoCore()
    shadow = core.shadow_learning
    payload = {
        "turn_id": "shadow-retry-turn",
        "user_text": "Кедр растёт в лесу",
        "echo_reply": "Поняла.",
        "created_at": 100.0,
    }
    shadow._save_observation(payload, [], "analysis_error", "temporary extractor error")
    shadow._save_observation(
        payload,
        [{"subject": "кедр", "relation": "LOCATED_IN", "object": "лес"}],
        "candidate",
    )
    rows = core.db.fetchall(
        "SELECT status, candidates_json, error_text FROM shadow_observations WHERE turn_id=?",
        ("shadow-retry-turn",),
    )
    core.shutdown()
    assert len(rows) == 1, rows
    assert rows[0][0] == "candidate", rows
    assert "кедр" in rows[0][1] and "лес" in rows[0][1], rows
    assert rows[0][2] == "", rows


def test_turn_identity_is_cleared_after_response_generation():
    core = EchoCore()
    seen = []

    def fake_generate(_text, turn_id=None):
        core._current_turn_id = turn_id or "generated-turn"
        seen.append(core._current_turn_id)
        return "ответ"

    core._generate_response_impl = fake_generate
    result = core.generate_response("проверка", turn_id="scoped-turn")
    assert result == "ответ", result
    assert seen == ["scoped-turn"], seen
    assert core._current_turn_id is None, core._current_turn_id

    def failing_generate(_text, turn_id=None):
        core._current_turn_id = turn_id or "generated-turn"
        raise RuntimeError("ожидаемая ошибка теста")

    core._generate_response_impl = failing_generate
    try:
        core.generate_response("ошибка", turn_id="failed-turn")
    except RuntimeError:
        pass
    else:
        raise AssertionError("Ожидалось исключение")
    assert core._current_turn_id is None, core._current_turn_id
    core.shutdown()


def test_early_response_uses_current_turn_source_text():
    core = EchoCore()
    core.mind = None
    core._current_user_text = "предыдущая реплика"
    core._turn_last_statement_before = {"source": "старый факт"}
    observed = []

    def early_path(text):
        observed.append((
            text,
            core._current_user_text,
            core._current_turn_id,
            core._turn_last_statement_before,
        ))
        return "ранний ответ"

    core._understand_and_respond = early_path
    result = core.generate_response("Новая реплика", turn_id="early-source-turn")
    assert result == "ранний ответ", result
    assert observed == [(
        "Новая реплика",
        "Новая реплика",
        "early-source-turn",
        {"source": "старый факт"},
    )], observed
    assert core._current_user_text == "предыдущая реплика", core._current_user_text
    assert core._current_turn_id is None, core._current_turn_id
    assert core._turn_last_statement_before == {"source": "старый факт"}
    core.shutdown()


def test_semantic_temporal_evidence_is_idempotent_per_clause():
    core = EchoCore()
    turn_id = "stable-semantic-turn"
    core._current_turn_id = turn_id
    understanding = core.understanding
    understanding.temporal_reasoner.parse = lambda _text: {
        "direction": "past",
        "anchor_utc": "2026-01-01T00:00:00+00:00",
        "interval_end_utc": None,
        "precision": "moment",
    }
    understanding.sem.props = lambda _frame: [
        SimpleNamespace(
            s="user", rel="EVENT", o="гулять",
            extra={"object": "парк"}, neg=False,
        ),
        SimpleNamespace(
            s="парк", rel="HAS_PROPERTY", o="зелёный",
            extra={}, neg=False,
        ),
    ]
    understanding.sem.say = lambda _prop: "сохранённое утверждение"
    understanding.sem.learn = lambda *_args: None
    understanding._episode_statement = lambda _text: None
    frame = SimpleNamespace(
        act="statement", sub={}, tense="past", pred="гулять",
        xcomp=None, subj=None,
    )

    for clause_id in ("0:0", "0:1", "0:0"):
        understanding._current_clause_id = clause_id
        understanding._interpret_inner(frame, "Я гулял в парке", learn_only=True)

    occurrence_ids = core.db.fetchall(
        "SELECT event_id FROM temporal_occurrences WHERE event_id LIKE ? ORDER BY event_id",
        (f"{turn_id}:semantic:%",),
    )
    observation_ids = core.db.fetchall(
        "SELECT event_id FROM temporal_observations WHERE event_id LIKE ? ORDER BY event_id",
        (f"{turn_id}:semantic:%",),
    )
    event_ids = core.db.fetchall(
        "SELECT event_id FROM temporal_events WHERE event_id LIKE ? ORDER BY event_id",
        (f"{turn_id}:semantic:%",),
    )
    core.shutdown()
    assert len(occurrence_ids) == 2, occurrence_ids
    assert len(observation_ids) == 2, observation_ids
    assert len(event_ids) == 2, event_ids
    assert len({row[0] for row in occurrence_ids}) == 2, occurrence_ids


def test_temporal_event_replay_returns_original_after_stale_sequence():
    core = EchoCore()
    first = core.time_sense.record_event(
        "Первоначальное описание", event_id="stale-sequence-event"
    )
    core.db.execute(
        "UPDATE temporal_state SET last_sequence=? WHERE id=1",
        (first["sequence"] - 1,),
    )
    replay = core.time_sense.record_event(
        "Изменённое описание при повторе", event_id="stale-sequence-event"
    )
    stored = core.db.fetchone(
        "SELECT description FROM temporal_events WHERE event_id=?",
        ("stale-sequence-event",),
    )[0]
    next_event = core.time_sense.record_event(
        "Новое событие после восстановления счётчика",
        event_id="event-after-stale-sequence",
    )
    next_stored = core.db.fetchone(
        "SELECT sequence FROM temporal_events WHERE event_id=?",
        ("event-after-stale-sequence",),
    )
    core.shutdown()
    assert replay["sequence"] == first["sequence"], replay
    assert replay["description"] == "Первоначальное описание", replay
    assert stored == "Первоначальное описание", stored
    assert next_stored and next_event["sequence"] == next_stored[0], next_event
    assert next_event["sequence"] > first["sequence"], next_event



def test_multi_part_fallback_keeps_one_complete_episode():
    core = EchoCore()
    core._current_turn_id = "multi-part-turn"
    core.mind = None
    core._find_unknown_word = lambda _text: None
    core.understanding.resolve = lambda value: value
    core.understanding.handle = lambda _text: (None, "Первая мысль. Вторая мысль.")
    core._trigger_induction = lambda _frame: None

    recorded_turn_ids = []
    original_remember = core._remember_episode

    def capture_episode_turn(user_text, response, frame, act):
        recorded_turn_ids.append(core._current_turn_id)
        return original_remember(user_text, response, frame, act)

    core._remember_episode = capture_episode_turn

    def respond(fragment):
        answer = f"Ответ: {fragment}"
        core._remember_episode(
            fragment, answer, {"action": "сказать", "actor": "user"}, "STATEMENT"
        )
        return answer

    core._respond = respond
    user_text = "Первая мысль. Вторая мысль."
    try:
        response = core._understand_and_respond(user_text)
        core.episodic.flush()
        rows = core.db.fetchall(
            "SELECT user_text, echo_response FROM life_history WHERE user_text=?",
            (user_text,),
        )
        assert len(rows) == 1, rows
        assert "Ответ: Первая мысль." in rows[0][1], rows
        assert "Ответ: Вторая мысль." in rows[0][1], rows
        assert recorded_turn_ids == [
            "multi-part-turn:fragment:1",
            "multi-part-turn:fragment:2",
            "multi-part-turn",
        ], recorded_turn_ids
        assert response == "Ответ: Первая мысль. Ответ: Вторая мысль.", response
    finally:
        core.shutdown()


def test_dialogue_outbox_does_not_return_unsaved_response():
    core = EchoCore()
    generated = []

    def generate(*_args, **_kwargs):
        generated.append("generated")
        return "Сформированный ответ"

    core.generate_response = generate
    turn_id = core.enqueue_dialogue_turn("Проверка отказа записи")
    original_execute = core.db.execute
    attempts = []

    def fail_ready_write(query, params=()):
        if "SET status='ready'" in query:
            attempts.append(query)
            raise OSError("эмулированная ошибка диска")
        return original_execute(query, params)

    core.db.execute = fail_ready_write
    try:
        try:
            core.process_dialogue_turn(turn_id)
        except RuntimeError as exc:
            assert "не сохранён" in str(exc), exc
        else:
            raise AssertionError("Нельзя возвращать ответ, который не закреплён в outbox")
        assert len(attempts) == 3, len(attempts)
        row = core.db.fetchone(
            "SELECT status, response FROM dialogue_outbox WHERE turn_id=?",
            (turn_id,),
        )
        assert row == ("processing", None), row
        core.acknowledge_dialogue_delivery(turn_id)
        assert core.db.fetchone(
            "SELECT status FROM dialogue_outbox WHERE turn_id=?", (turn_id,)
        )[0] == "processing"
    finally:
        core.db.execute = original_execute

    recovered = core.recover_dialogue_turns()
    assert any(item["turn_id"] == turn_id and item["status"] == "queued" for item in recovered), recovered
    assert core.process_dialogue_turn(turn_id) == "Сформированный ответ"
    assert len(generated) == 2, generated
    assert core.db.fetchone(
        "SELECT status, response FROM dialogue_outbox WHERE turn_id=?", (turn_id,)
    ) == ("ready", "Сформированный ответ")
    core.shutdown()


def test_dialogue_callback_schedule_failure_releases_shutdown_barrier():
    class BrokenRoot:
        def after(self, *_args):
            raise RuntimeError("Tk event loop unavailable")

    app = AssistantGUI.__new__(AssistantGUI)
    app.root = BrokenRoot()
    app._dialogue_queue_lock = threading.Lock()
    app._pending_response_callbacks = 1
    app.core = SimpleNamespace(
        logger=SimpleNamespace(error=lambda *_args, **_kwargs: None)
    )

    scheduled = app._schedule_dialogue_callback(lambda: None)

    assert scheduled is False
    assert app._pending_response_callbacks == 0


def test_dialogue_outbox_processes_once_and_acknowledges_delivery():
    core = EchoCore()
    calls = []

    def generate(text, teaching_mode=None, turn_id=None):
        calls.append((text, teaching_mode, turn_id))
        return "Сохранённый ответ"

    core.generate_response = generate
    turn_id = core.enqueue_dialogue_turn("Проверка очереди", teaching_mode=False)
    first = core.process_dialogue_turn(turn_id)
    second = core.process_dialogue_turn(turn_id)
    ready = core.db.fetchone(
        "SELECT status, response FROM dialogue_outbox WHERE turn_id=?",
        (turn_id,),
    )
    core.acknowledge_dialogue_delivery(turn_id)
    core.acknowledge_dialogue_delivery(turn_id)
    delivered = core.db.fetchone(
        "SELECT status, response, delivered_at FROM dialogue_outbox WHERE turn_id=?",
        (turn_id,),
    )
    core.shutdown()

    assert first == second == "Сохранённый ответ", (first, second)
    assert calls == [("Проверка очереди", False, turn_id)], calls
    assert ready == ("ready", "Сохранённый ответ"), ready
    assert delivered[0] == "delivered" and delivered[1] == "Сохранённый ответ", delivered
    assert delivered[2] is not None, delivered


def test_dialogue_outbox_recovers_processing_and_preserves_ready_responses():
    core = EchoCore()
    processing_id = core.enqueue_dialogue_turn("Незавершённый ход")
    ready_id = core.enqueue_dialogue_turn("Готовый ход")
    core.db.execute(
        "UPDATE dialogue_outbox SET status='processing' WHERE turn_id=?",
        (processing_id,),
    )
    core.db.execute(
        "UPDATE dialogue_outbox SET status='ready', response=? WHERE turn_id=?",
        ("Уже готово", ready_id),
    )
    recovered = core.recover_dialogue_turns()
    states = {
        item["turn_id"]: (item["status"], item["response"])
        for item in recovered
    }
    core.shutdown()

    assert states[processing_id] == ("queued", None), states
    assert states[ready_id] == ("ready", "Уже готово"), states


def test_core_shutdown_stops_db_workers_before_snapshot_and_close():
    core = EchoCore.__new__(EchoCore)
    events = []
    core._closed = False
    core.logger = SimpleNamespace(
        info=lambda *_args: None,
        error=lambda *_args: None,
        warning=lambda *_args: None,
        critical=lambda *_args: None,
    )
    core.shadow_learning = SimpleNamespace(stop=lambda: events.append("shadow_stop") or True)
    core.episodic = SimpleNamespace(stop=lambda: events.append("episodic_stop"))
    core.homeostasis = SimpleNamespace(stop=lambda: events.append("homeostasis_stop"))
    core.proactive_pulse = SimpleNamespace(stop=lambda: events.append("proactive_stop"))
    core.guard = SimpleNamespace(snapshot_learned=lambda *_args: events.append("snapshot"))
    core.time_sense = SimpleNamespace(
        now=lambda: events.append("time_now") or {
            "utc": "2026-12-24T00:00:00Z", "session_elapsed_seconds": 3,
        },
        record_event=lambda *_args, **_kwargs: events.append("time_event"),
        checkpoint=lambda: events.append("checkpoint"),
    )
    core.self_model = SimpleNamespace(
        set_identity_note=lambda *_args, **_kwargs: events.append("identity")
    )
    core.db = SimpleNamespace(close=lambda: events.append("db_close"))

    core.shutdown()

    assert events.index("shadow_stop") < events.index("snapshot"), events
    assert events.index("episodic_stop") < events.index("snapshot"), events
    assert events.index("snapshot") < events.index("time_event") < events.index("db_close"), events
    assert events[-1] == "db_close", events


def test_core_keeps_database_open_if_shadow_worker_did_not_stop():
    core = EchoCore.__new__(EchoCore)
    events = []
    core._closed = False
    core.logger = SimpleNamespace(
        info=lambda *_args: None,
        error=lambda *_args: None,
        warning=lambda *_args: None,
        critical=lambda *_args: events.append("unsafe_close_prevented"),
    )
    stop_results = iter([False, True])
    core.shadow_learning = SimpleNamespace(stop=lambda: next(stop_results))
    core.episodic = SimpleNamespace(stop=lambda: events.append("episodic_stop"))
    core.homeostasis = None
    core.proactive_pulse = None
    core.guard = SimpleNamespace(snapshot_learned=lambda *_args: events.append("snapshot"))
    core.db = SimpleNamespace(close=lambda: events.append("db_close"))

    core.shutdown()

    assert "episodic_stop" in events
    assert "unsafe_close_prevented" in events
    assert "snapshot" not in events
    assert "db_close" not in events
    assert core._closed is False

    core.shutdown()
    assert events.count("db_close") == 1, events
    assert core._closed is True


def test_gui_background_worker_is_tracked_until_completion():
    app = AssistantGUI.__new__(AssistantGUI)
    app._closing = False
    app._background_threads = set()
    app._background_threads_lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()

    def work():
        started.set()
        release.wait(timeout=3)

    worker = app._start_background_worker(work, name="test-echo-worker")
    assert worker is not None
    assert started.wait(timeout=1)
    assert app._has_active_background_workers()
    release.set()
    worker.join(timeout=2)

    assert not worker.is_alive()
    assert not app._has_active_background_workers()


def test_gui_waits_for_pending_core_sensitive_callback():
    class FakeRoot:
        def __init__(self):
            self.callbacks = []

        def after(self, _delay, callback):
            self.callbacks.append(callback)

    app = AssistantGUI.__new__(AssistantGUI)
    app._closing = False
    app._background_threads = set()
    app._background_threads_lock = threading.Lock()
    app._pending_background_callbacks = 0
    app.root = FakeRoot()
    calls = []

    assert app._schedule_background_callback(lambda: calls.append("ran"))
    assert app._pending_background_callbacks == 1
    app._closing = True
    app.root.callbacks[0]()

    assert calls == [], calls
    assert app._pending_background_callbacks == 0


def test_gui_does_not_start_new_worker_after_close_begins():
    app = AssistantGUI.__new__(AssistantGUI)
    app._closing = True
    app._background_threads = set()
    app._background_threads_lock = threading.Lock()

    worker = app._start_background_worker(lambda: None, name="late-echo-worker")

    assert worker is None
    assert not app._background_threads


def test_episodic_stop_waits_for_writer_before_returning():
    started = threading.Event()
    release = threading.Event()

    def writer_work():
        started.set()
        release.wait(timeout=3)

    worker = threading.Thread(target=writer_work, name="test-episodic-writer")
    worker.start()
    assert started.wait(timeout=1)

    episodic = EpisodicMemory.__new__(EpisodicMemory)
    episodic._stop_event = threading.Event()
    episodic._writer_thread = worker
    episodic._decay_thread = None
    episodic.flush = lambda: 0
    episodic.logger = SimpleNamespace(info=lambda *_args: None)

    stopper = threading.Thread(target=episodic.stop, name="test-episodic-stop")
    stopper.start()
    time.sleep(0.05)
    assert stopper.is_alive(), "stop() вернулся до завершения writer"

    release.set()
    stopper.join(timeout=2)
    assert not stopper.is_alive()
    assert episodic._writer_thread is None


def test_pending_teach_early_return_finalizes_episode():
    core = EchoCore()
    core.mind = SimpleNamespace()
    core.dialogue_controller.pending_teach.is_active = lambda: True
    delivered = "Ответ на объяснение слова."

    def respond(text):
        core._remember_episode(text, "Черновик ответа", None, "ACTIVE_LEARNING")
        return delivered

    core._understand_and_respond = respond
    result = core._generate_response_impl(
        "Объяснение", turn_id="pending-teach-finalization-turn"
    )
    episode_id = core.db.fetchone(
        "SELECT episode_key FROM life_history WHERE user_text=?",
        ("Объяснение",),
    )[0]
    episode = core.memory.episodic.get_episode_by_key(episode_id)
    core.shutdown()

    assert result == delivered, result
    assert episode["echo_response"] == delivered, episode
    assert core._last_episode_id is None, core._last_episode_id


def test_episode_without_mind_is_finalized_and_cleared():
    core = EchoCore()
    core.mind = None
    delivered = "Ответ без отдельного этапа Mind.finish()."

    def respond(text):
        core._remember_episode(text, delivered, None, "NO_MIND")
        return delivered

    core._understand_and_respond = respond
    result = core._generate_response_impl(
        "Ход без Mind", turn_id="no-mind-finalization-turn"
    )
    episode_id = core.db.fetchone(
        "SELECT episode_key FROM life_history WHERE user_text=?",
        ("Ход без Mind",),
    )[0]
    episode = core.memory.episodic.get_episode_by_key(episode_id)
    finalized = core.db.fetchone(
        "SELECT echo_response FROM episode_finalizations WHERE episode_key=?",
        (episode_id,),
    )
    core.shutdown()

    assert result == delivered, result
    assert episode["echo_response"] == delivered, episode
    assert finalized and finalized[0] == delivered, finalized
    assert core._last_episode_id is None, core._last_episode_id


def test_replayed_episode_does_not_duplicate_buffer_or_consolidation_count():
    core = EchoCore()
    first = core.memory.remember_episode(
        "Повторный эпизод", "Первый черновик", turn_id="episode-replay-turn"
    )
    second = core.memory.remember_episode(
        "Повторный эпизод", "Повторный черновик", turn_id="episode-replay-turn"
    )
    buffered = len(core.memory.episodic._buffer)
    counter = core.memory._episode_counter
    core.memory.episodic.flush()
    rows = core.db.fetchall(
        "SELECT episode_key, echo_response FROM life_history WHERE user_text=?",
        ("Повторный эпизод",),
    )
    core.shutdown()

    assert first == second, (first, second)
    assert buffered == 1, buffered
    assert counter == 1, counter
    assert len(rows) == 1 and rows[0][0] == first, rows
    assert rows[0][1] == "Первый черновик", rows


def test_echo_core_finalizes_episode_after_mind_changes_reply():
    core = EchoCore()
    draft = "Черновой ответ."
    delivered = "Ответ после Mind.finish()."
    core._find_unknown_word = lambda _text: None
    core._safe_post = lambda *_args: None

    def remember_draft(text, **_kwargs):
        core._remember_episode(text, draft, None, "TEST")
        return draft

    core._understand_and_respond = remember_draft

    def finish(_text, reply):
        assert reply == draft, reply
        return delivered

    core.mind = SimpleNamespace(
        begin=lambda _text: None,
        perceive=lambda _text: None,
        _frame=lambda _text: None,
        reflect=lambda *_args: None,
        finish=finish,
        current=None,
    )
    response = core._generate_response_impl(
        "Проверка полного цикла", turn_id="core-finalization-turn"
    )
    episode_id = core.memory.episodic.db.fetchone(
        "SELECT episode_key FROM life_history WHERE user_text=?",
        ("Проверка полного цикла",),
    )[0]
    episode = core.memory.episodic.get_episode_by_key(episode_id)
    core.shutdown()

    assert response == delivered, response
    assert episode["echo_response"] == delivered, episode


def test_finalized_episode_exposes_delivered_response_without_rewriting_history():
    core = EchoCore()
    turn_id = "finalized-episode-turn"
    original_reply = "Черновой ответ."
    delivered_reply = "Окончательный ответ после раздумья."
    episode_id = core.memory.remember_episode(
        "Проверка финализации эпизода", original_reply,
        importance=0.7, turn_id=turn_id,
    )
    episodic = core.memory.episodic
    episodic.flush()
    assert episodic.finalize_episode(episode_id, delivered_reply)
    assert episodic.finalize_episode(episode_id, delivered_reply)
    assert episodic.finalize_episode(episode_id, "Промежуточная новая версия.")
    assert episodic.finalize_episode(episode_id, delivered_reply)
    assert episodic.finalize_episode(episode_id, delivered_reply)

    preserved = core.db.fetchone(
        "SELECT echo_response FROM life_history WHERE episode_key=?",
        (episode_id,),
    )[0]
    finalizations = core.db.fetchone(
        "SELECT COUNT(*) FROM episode_finalizations WHERE episode_key=?",
        (episode_id,),
    )[0]
    indexed = core.db.fetchone(
        "SELECT echo_response FROM episodic_log WHERE episode_key=?",
        (episode_id,),
    )[0]
    by_key = episodic.get_episode_by_key(episode_id)
    recent = next(
        item for item in episodic.get_recent_context(limit=20)
        if item["episode_key"] == episode_id
    )
    searched = episodic.search("Окончательный ответ после раздумья", limit=10)
    search_match = next(item for item in searched if item["episode_key"] == episode_id)
    core.shutdown()

    assert preserved == original_reply, preserved
    assert finalizations == 3, finalizations
    assert indexed == delivered_reply, indexed
    assert by_key["echo_response"] == delivered_reply, by_key
    assert recent["echo_response"] == delivered_reply, recent
    assert search_match["echo_response"] == delivered_reply, search_match


def test_rejected_fact_is_forgotten():
    a = session(["Луна это звезда", "Нет", "Что такое луна?"])
    assert "звезда" not in a[2], a[2]


def test_no_duplicate_edges():
    session(["Сокол это птица", "Сокол это птица"])
    core = EchoCore()
    n = core.db.fetchone(
        "SELECT COUNT(*) FROM graph_edges WHERE source_node_id='сокол' AND target_node_id='птица'"
    )[0]
    core.shutdown()
    assert n == 1, n


def test_adjective_property_is_learned():
    a = session(["Огонь горячий", "Красное яблоко", "Доброе утро"])
    assert "огонь — горячий" in a[0], a[0]
    assert "яблоко — красное" in a[1], a[1]
    assert "запомнила" not in a[2], a[2]
    b = session(["Что такое огонь?"])
    assert "горячий" in b[0], b[0]


def test_imported_laws_load_once():
    session([])
    session([])
    core = EchoCore()
    n = core.db.fetchone("SELECT COUNT(*) FROM survival_matrix WHERE tags LIKE '%alter_echo%'")[0]
    core.shutdown()
    assert n == 27, n


if __name__ == "__main__":
    for t in (test_memory_survives_restart, test_markdown_facts_survive_restart, test_replayed_fact_in_same_turn_counts_once, test_replayed_fact_does_not_repeat_learning_fatigue, test_replayed_temporal_occurrence_counts_once, test_replayed_frame_side_effects_count_once, test_self_state_snapshot_is_idempotent_per_episode, test_replayed_temporal_events_and_observations_count_once, test_turn_identity_is_cleared_after_response_generation, test_shadow_observation_retry_replaces_error_without_duplicate, test_early_response_uses_current_turn_source_text, test_semantic_temporal_evidence_is_idempotent_per_clause, test_temporal_event_replay_returns_original_after_stale_sequence, test_multi_part_fallback_keeps_one_complete_episode, test_rejected_fact_is_forgotten, test_no_duplicate_edges,
              test_core_shutdown_stops_db_workers_before_snapshot_and_close,
              test_core_keeps_database_open_if_shadow_worker_did_not_stop,
              test_gui_background_worker_is_tracked_until_completion,
              test_gui_waits_for_pending_core_sensitive_callback,
              test_gui_does_not_start_new_worker_after_close_begins,
              test_episodic_stop_waits_for_writer_before_returning,
              test_dialogue_outbox_does_not_return_unsaved_response,
              test_dialogue_callback_schedule_failure_releases_shutdown_barrier,
              test_dialogue_outbox_processes_once_and_acknowledges_delivery,
              test_dialogue_outbox_recovers_processing_and_preserves_ready_responses,
              test_pending_teach_early_return_finalizes_episode,
              test_episode_without_mind_is_finalized_and_cleared,
              test_replayed_episode_does_not_duplicate_buffer_or_consolidation_count,
              test_echo_core_finalizes_episode_after_mind_changes_reply,
              test_finalized_episode_exposes_delivered_response_without_rewriting_history,
              test_adjective_property_is_learned, test_imported_laws_load_once):
        t()
        print(f"✅ {t.__name__}")
    print("\n=== Память между сессиями работает ===")
