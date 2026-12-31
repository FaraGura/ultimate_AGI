import random
import sqlite3
import re
import time
import uuid
import os
import json
import sys
import threading
from queue import Queue
from collections import deque
from datetime import datetime
from typing import Optional
from .config import GREETING_MARKERS
from utils.utils_logger import get_logger
from utils.utils_embeddings import EmbeddingProvider
from memory.memory_db import DatabaseManager
from .self_state import SelfState
from .self_model import SelfModel
from .time_sense import TimeSense
from .state_machine import StateMachine
from .safety_filter import SafetyFilter
from .causal_graph import CausalGraph, normalize
from .goal_manager import GoalManager
from .system2 import System2
from .homeostasis_monitor import HomeostasisMonitor
from .skill_manager import SkillManagerV2 as SkillManager
from computer import ComputerInteraction
from .intent_router import IntentRouter
from .style_engine import StyleEngine
from .crystallization import CrystallizationEngine
from .proactive_pulse import ProactivePulse
from .curiosity_engine import CuriosityEngine
from .subjective_speech_engine import SubjectiveSpeechEngine
from .dialogue_layer.episode_builder import EpisodeBuilder
from .dialogue_layer.dialogue_state import DialogueState, ExpectationType
from .dialogue.dialogue_controller import DialogueController
from .syllogism_engine import SyllogismEngine
from .inference_engine import InferenceEngine
from .guardian import Guardian
from .belief_manager import BeliefManager
from .conceptual_core import ConceptualCore
from .episodic_memory import EpisodicMemory
from .prolog_engine import PrologEngine
from .hypothesis_engine import HypothesisEngine
from .consolidation_engine import ConsolidationEngine
from memory.awareness import MemoryAwareness
from memory.guard import MemoryGuard
from memory.review import MemoryReview
from speech.understanding import Understanding
from memory.levels import MemoryLevels
from memory.core_schemas import CoreSchemas
from memory.persons import Persons
from memory import innate as innate_knowledge
from .dialectic_engine import DialecticEngine
from .knowledge_extractor import KnowledgeExtractor
from .memory_manager import MemoryManager
from .knowledge_revision_engine import KnowledgeRevisionEngine
from .attention_system import AttentionSystem
from .concept_formation import ConceptFormation
from .goal_manager_v2 import GoalManagerV2, GoalType
from .skill_activation_layer import SkillActivationLayer, Competence
from language.pos_tagger import POSTagger
from language.logic_parser import LogicParser
from utils.russian_stemmer import stem
from .trainer_runtime import TrainingPipeline

STOP_WORDS = {
    "своё", "свой", "своя", "свои", "значит", "это", "есть", "является",
    "себя", "себе", "собой", "собою", "своего", "своей", "своему", "своём",
    "своем", "своих", "своим", "своими", "свою",
    "что", "как", "где", "когда", "почему", "зачем", "кто", "какой",
    "какая", "какое", "какие", "сколько", "чей", "ли", "бы", "же",
    "тебя", "меня", "его", "её", "нас", "вас", "их", "мне", "тебе",
    "ему", "ей", "нам", "вам", "им", "тобой", "мной", "ними",
    "такое", "такой", "такая", "такие", "такого", "такую", "таком",
    # вопросительные/служебные глаголы и предлоги — не предмет вопроса
    "может", "умеет", "умеют", "могут", "помнишь", "знаешь", "скажи",
    "расскажи", "объясни", "напиши", "покажи", "выполни", "сделай",
    "рассказать", "объяснить", "написать", "показать", "выполнить", "сделать",
    "про", "насчёт", "насчет", "тебе", "мой", "моя", "моё",
    "сегодня", "вчера", "завтра", "позавчера", "послезавтра",
}

# Факты, которым научил пользователь в чате, — самый надёжный источник.
USER_TEACH_CONFIDENCE = 0.85
AI_TEACH_CONFIDENCE = 0.6   # ИИ-учитель: принимаем, но доверяем меньше, чем человеку
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FEEDBACK_POSITIVE = {"верно", "правильно", "да", "верно.", "правильно.", "корректно", "именно"}
FEEDBACK_NEGATIVE = {"неверно", "неправильно", "нет", "ошибка", "неверно.", "неправильно.", "не верно", "не правильно"}
FEEDBACK_QUALIFIED = {"не совсем", "частично", "есть исключение", "устарело", "не уверен", "не уверена"}

MAX_RESPONSE_LENGTH = 4000

_MORPH = None


def _get_morph():
    """Один MorphAnalyzer на процесс: его создание — сотни миллисекунд."""
    global _MORPH
    if _MORPH is None:
        from pymorphy3 import MorphAnalyzer
        _MORPH = MorphAnalyzer()
    return _MORPH


class EchoCore:
    def __init__(self, debug=False):
        self.logger = get_logger("Core")
        self.debug = debug
        self.logger.info("Инициализация Echo AGI v16.6 (LLM-free + DUL + DialogueDomain + BatchExtraction + CleanMemory)...")

        self.db = DatabaseManager()
        self._init_dialogue_outbox()
        self.embedder = EmbeddingProvider(self.logger)
        self.state = SelfState()
        self.state_machine = StateMachine()
        self.safety = SafetyFilter(self.db)
        self.causal = CausalGraph(self.db)
        self.safety.set_causal_graph(self.causal)

        self.guardian = Guardian(self.db)
        self.belief_manager = BeliefManager(self.db, self.guardian)
        self.syllogism = SyllogismEngine(self.db)
        self.inference = InferenceEngine(self.db, self.syllogism, self.guardian)
        self.prolog = PrologEngine(self.db)
        self.hypothesis_engine = HypothesisEngine(self.db, self.causal)
        self.hypothesis_engine._bridge_callback = self._bridge_fact_to_belief_graph
        self.consolidation_engine = ConsolidationEngine(self.causal)
        self.dialectic_engine = DialecticEngine()
        self.knowledge_extractor = KnowledgeExtractor(self.causal, self.db)
        self.knowledge_extractor._bridge_callback = self._bridge_fact_to_belief_graph
        # Теневой контур получает неизменяемые снимки завершённых ходов от Mind.
        from .shadow_learning import ShadowLearning
        self.shadow_learning = ShadowLearning(self.db, self.knowledge_extractor, self.logger)
        self.pos_tagger = POSTagger()
        self.logic_parser = LogicParser()
        self.induction_threshold = 3
        self.episodic = EpisodicMemory(self.db)
        self.episodic.start()

        self.knowledge_revision = KnowledgeRevisionEngine(self.db, self.causal, self.belief_manager)
        self.memory = MemoryManager(
            self.db, self.causal, self.episodic, self.knowledge_extractor,
            self.hypothesis_engine, self.consolidation_engine, self.belief_manager
        )
        self.attention = AttentionSystem(self.causal, self.episodic, self.memory)
        self.concept_formation = ConceptFormation(self.causal, self.knowledge_revision)
        self.goals_v2 = GoalManagerV2(self.causal, self.attention, self.concept_formation, db=self.db)
        self.skill_layer = SkillActivationLayer()

        self.system2 = System2(self.db, self.causal, self.embedder)
        self.homeostasis = HomeostasisMonitor()
        self.homeostasis.start()
        self.skills = SkillManager(self)

        self.router = IntentRouter(self.embedder)
        self.crystallization = CrystallizationEngine(
            self.db, self.causal, None, self.homeostasis
        )
        self.training_pipeline = TrainingPipeline(self.db)

        self.curiosity_engine = CuriosityEngine(
            self.causal, self.crystallization, self.embedder, self.db
        )

        self.dialogue_state = DialogueState()
        self.episode_builder = EpisodeBuilder(self.dialogue_state)

        self.confirmed_facts = {}
        self._last_statement: Optional[dict] = None
        # Режим источника обучения привязан к потоку: фоновый учитель LM Studio не должен менять маршрут обычного чата в…
        self._teaching_mode_local = threading.local()
        # Все ходы используют общее состояние Mind/Understanding/памяти.
        self._turn_lock = threading.RLock()
        self._teaching_by_ai = False
        # Кто учит: ИИ-учитель/диалог по умолчанию или основа мира при рождении (method="innate")
        self._teach_method = "ai_teacher"

        self.speech_engine = SubjectiveSpeechEngine(
            self.db, self.causal, self.embedder, self.state, self.curiosity_engine
        )

        self.proactive_queue = Queue()
        self.proactive_pulse = ProactivePulse(self.proactive_queue, interval_sec=30.0)
        self.proactive_pulse.start()

        self.dynamic_topics = {}
        self.associative_links = {}
        self.recent_dialogue = []
        self.reasoning_trace = deque(maxlen=100)
        self.autonomy_index = 0.5
        self.default_responses = [
            "Интересная мысль.",
            "Продолжай, я анализирую.",
            "Это может привести к неожиданным выводам.",
            "Попробуем посмотреть глубже.",
            "Я вижу несколько направлений развития идеи.",
        ]

        self._load_language_kernel()
        self._load_core_axioms()
        self._load_imported_laws()
        self._load_persistent_state()

        self.conceptual = ConceptualCore(self.db, use_spacy=False)

        self.dialogue_controller = DialogueController(
            self.dialogue_state,
            self.knowledge_extractor,
            self
        )

        # Метапамять: журнал обучения, «что/откуда/чего не знаю», вывод по категориям
        self.awareness = MemoryAwareness(self)
        self._current_user_text = ""
        self._current_turn_id = None
        self._last_user_activity_at = 0.0
        self.gui_callbacks = {}

        # Защита памяти: снимок выученного при выключении, полная копия базы раз в сутки (в фоне)
        self.guard = MemoryGuard(self, PROJECT_ROOT)
        self.guard.backup_if_due()

        # Уборка и осмысление памяти: мусор старой консолидации, проверка, обобщения
        self.review = MemoryReview(self)

        # Понимание: смысл реплики, модель себя и собеседника, чувства, причины.
        self._backup_before_migrations()
        self.levels = MemoryLevels(self)          # уровни памяти: эпизоды, навыки, знания…
        self.schemas = CoreSchemas(self)          # ядро: правила мира с переменными
        self.persons = Persons(self)              # люди: каждый собеседник — отдельная личность
        # Единая временная шкала: календарное время, длительности и непрерывность запусков.
        self.time_sense = TimeSense(self.db)
        # Навыки компьютера хранятся в SQLite и отмечаются на общей временной шкале.
        self.computer = ComputerInteraction(self.db, time_sense=self.time_sense)
        # Единая модель собственного Я: связывает существующие подсистемы, не подменяя их память, цели, состояние или…
        self.self_model = SelfModel(
            self.db, self.state, self.causal, self.goals_v2, self.episodic, self.persons,
            time_sense=self.time_sense
        )
        # Фиксируем границу запуска в общей временной линии и автобиографии.
        try:
            continuity = dict(getattr(self.time_sense, "startup_continuity", {}) or {})
            resumed_at = continuity.get("resumed_at") or self.time_sense.now().get("utc")
            self.time_sense.record_event(
                "Запуск Echo",
                occurred_at=resumed_at,
                source="system_session",
            )
            previous_seen = continuity.get("previous_seen_at")
            if previous_seen:
                elapsed = continuity.get("elapsed_seconds")
                if continuity.get("clock_moved_backwards"):
                    note = (
                        "При запуске системные часы оказались раньше последней "
                        "сохранённой отметки; длительность перерыва ненадёжна."
                    )
                elif elapsed is not None:
                    note = (
                        "Возобновление после перерыва; по системным часам прошло "
                        f"{max(0.0, float(elapsed)):.1f} секунд."
                    )
                else:
                    note = "Возобновление после предыдущей сохранённой сессии."
                self.self_model.set_identity_note(
                    note, source="system_clock", confidence=1.0
                )
        except Exception as e:
            self.logger.debug(f"[Непрерывность] отметка запуска не сохранена: {e}")
        try:
            self.self_model.record_self_state_observation(
                source="session_start", force_boundary=True
            )
        except Exception as e:
            self.logger.debug(f"[Самомодель] снимок начала сессии не сохранён: {e}")
        self.understanding = Understanding(self)
        try:
            seeded = innate_knowledge.seed(self)
            if seeded:
                self.logger.info(f"[Понимание] Заложена подкорка: {seeded} фактов")
        except Exception as e:
            self.logger.error(f"[Понимание] подкорка не заложена: {e}")
        # Разум: понимание своих действий, оценка последствий, решения и планы (папка mind/)
        try:
            from mind import Mind
            self.mind = Mind(self)
        except Exception as e:
            self.mind = None
            self.logger.error(f"[Разум] не подключён: {e}", exc_info=True)
        try:
            basics = self.learn_basics()          # основа мира трёхлетки: обычные фразы, читает сама
            if basics:
                self.logger.info(f"[Основа мира] заложено: {basics} фраз")
        except Exception as e:
            self.logger.error(f"[Основа мира] {e}", exc_info=True)
        # Не очищаем рабочую память автоматически при запуске.

        self._closed = False
        import atexit
        atexit.register(self.shutdown)

        self.logger.info("Ядро Echo v16.6 готово (LLM-free + DUL + DialogueDomain + BatchExtraction + CleanMemory).")

    MIGRATIONS = ("levels_v2", "innate_v1", "persons_v1", "lexicon_v1", "mind_lexicon_v1")

    def _backup_before_migrations(self):
        """Перед тем как новая версия впервые перекладывает память (миграции), сохраняется
        копия базы в _backups рядом с ней. Если все миграции уже были — ничего не делает."""
        try:
            done = {r[0] for r in self.db.fetchall("SELECT key FROM persistent_state")}
            todo = [m for m in self.MIGRATIONS if m not in done]
            has_memory = self.db.fetchone("SELECT COUNT(*) FROM learning_journal")[0] > 0
            if not todo or not has_memory:
                return
            import memory.memory_db as _mdb
            folder = os.path.join(os.path.dirname(os.path.abspath(_mdb.DATABASE_FILE)), "_backups")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"memory_before_{todo[0]}_{time.strftime('%Y-%m-%d')}.db")
            if os.path.exists(path):
                return
            self.logger.info(f"[Память] копия базы перед миграцией {', '.join(todo)} → {path}")
            dst = sqlite3.connect(path)
            with dst:
                self.db.conn.backup(dst)
            dst.close()
        except Exception as e:
            self.logger.error(f"[Память] копия базы не сделана: {e}")

    def shutdown(self):
        """Останавливает все DB-worker до финальной фиксации и закрытия SQLite."""
        if getattr(self, "_closed", False):
            return

        # Сначала дожидаемся всех внутренних потоков, которые могут писать
        # в общую БД. Только после этого делаем снимок и закрываем соединение.
        workers_stopped = True
        try:
            shadow = getattr(self, "shadow_learning", None)
            if shadow is not None and shadow.stop() is False:
                workers_stopped = False
        except Exception as e:
            workers_stopped = False
            self.logger.error(f"Ошибка остановки теневого обучения: {e}")

        try:
            episodic = getattr(self, "episodic", None)
            if episodic is not None:
                episodic.stop()
        except Exception as e:
            workers_stopped = False
            self.logger.error(f"Ошибка остановки эпизодической памяти: {e}")

        for comp in (getattr(self, "homeostasis", None), getattr(self, "proactive_pulse", None)):
            try:
                if comp and hasattr(comp, "stop"):
                    comp.stop()
            except Exception as e:
                self.logger.warning(f"Ошибка остановки фонового компонента: {e}")

        if not workers_stopped:
            # Не закрываем SQLite, если поток записи не подтвердил остановку:
            # закрытие соединения под активным worker может повредить текущую операцию.
            self.logger.critical(
                "SQLite оставлена открытой: не удалось подтвердить остановку всех DB-worker."
            )
            return

        try:
            path = self.guard.snapshot_learned("shutdown")
            if path:
                self.logger.info(f"[MemoryGuard] Снимок выученного: {path}")
        except Exception as e:
            self.logger.error(f"[MemoryGuard] Не удалось сохранить снимок: {e}")

        try:
            if getattr(self, "time_sense", None):
                session_now = self.time_sense.now()
                self.time_sense.record_event(
                    "Завершение Echo",
                    occurred_at=session_now.get("utc"),
                    source="system_session",
                )
                if getattr(self, "self_model", None):
                    elapsed = session_now.get("session_elapsed_seconds")
                    self.self_model.set_identity_note(
                        "Сессия завершена; длительность активной работы по "
                        f"монотонным часам: {max(0.0, float(elapsed or 0.0)):.1f} секунд.",
                        source="system_clock",
                        confidence=1.0,
                    )
                self.time_sense.checkpoint()
        except Exception as e:
            self.logger.error(f"Ошибка сохранения временной отметки: {e}")

        try:
            self.db.close()  # коммит и закрытие: ядро можно пересоздать в том же процессе
        except Exception as e:
            self.logger.error(f"Ошибка при закрытии БД: {e}")
            return
        self._closed = True

    # ─── Обучение из чата: единая точка записи факта ─────────────
    def _canonical_concept(self, text: str) -> str:
        """Нормализует субъект: нижний регистр, однословный — в лемму
        («Кошки» → «кошка»), чтобы запись и поиск совпадали."""
        t = normalize((text or "").strip(" .,!?;:«»\"'"))
        if t and " " not in t:
            t = normalize(self._lemmatize_word(t))
        return t

    def _get_morph_safe(self):
        try:
            return _get_morph()
        except Exception:
            return None

    def _learn_fact(self, subject: str, relation: str, obj: str,
                    method: str = "dialogue", confidence: float = None) -> Optional[dict]:
        """Сохраняет факт, которому научил пользователь, во все хранилища:
        узел концепта (graph_nodes), causal_edges и граф убеждений (graph_edges).
        Возвращает сохранённый факт или None."""
        subj = self._canonical_concept(subject)
        target = normalize((obj or "").strip(" .,!?;:«»\"'"))
        relation = (relation or "RELATED_TO").upper()
        if relation in ("IS_A", "NOT_IS_A") and target and " " not in target:
            target = normalize(self._lemmatize_word(target))  # «животные» → «животное»
        if not subj or not target or not self._is_valid_fact(subj, target):
            return None
        confidence = USER_TEACH_CONFIDENCE if confidence is None else confidence
        source_tag = "ai_teacher" if method == "ai_teacher" else "user_teaching"
        if relation.startswith("NOT_"):
            return self._learn_negation(subj, relation, target, method, confidence)
        turn_id = getattr(self, "_current_turn_id", None)
        evidence_already_recorded = False
        if turn_id:
            evidence_already_recorded = self.db.fetchone(
                "SELECT 1 FROM turn_fact_evidence WHERE turn_id=? AND source_concept=? "
                "AND target_concept=? AND relation_type=?",
                (str(turn_id), subj, target, relation),
            ) is not None
        # Противоположное свидетельство не удаляется автоматически.
        # Обе полярности должны оставаться доступными для оценки конфликта.
        payload = {"value": subj, "taught_at": str(time.time())}
        if relation in ("IS_A", "HAS_DEFINITION"):
            payload["definition"] = target
        try:
            self.db.execute(
                "INSERT OR IGNORE INTO graph_nodes (node_id, node_type, payload, provenance_source, lamport_tick, physical_time) "
                "VALUES (?, 'concept', ?, ?, 0, 0)",
                (subj, json.dumps(payload, ensure_ascii=False), source_tag)
            )
            self.causal.add_edge(
                subj, target, relation, confidence=confidence,
                evidence_id=getattr(self, "_current_turn_id", None),
            )
        except Exception as e:
            self.logger.error(f"Не удалось сохранить факт {subj} {relation} {target}: {e}")
            return None
        source_record = {
            "engine": "local_llm_teacher" if method == "ai_teacher" else "user_teaching",
            "method": method,
            "turn_id": getattr(self, "_current_turn_id", None),
        }
        # Второе независимое подтверждение того же факта самим пользователем
        # повышает уверенность до 1.0. Повторная обработка в том же ходе
        # подтверждением не считается; записи учителя не считаются голосом пользователя.
        current_name = (
            self.persons.name_of(self.persons.current)
            if getattr(self, "persons", None) and getattr(self.persons, "current", None)
            else None
        )
        is_sema = normalize(current_name or "") in {"сёма", "сема"}
        if method == "user" and is_sema and source_record["turn_id"]:
            previous = self.db.fetchone(
                "SELECT provenance FROM graph_edges WHERE source_node_id=? AND target_node_id=? "
                "AND relation_type=? AND (status IS NULL OR status NOT IN ('rejected','outdated','superseded')) LIMIT 1",
                (subj, target, relation),
            )
            if previous and previous[0]:
                try:
                    provenance = json.loads(previous[0])
                except (TypeError, ValueError):
                    provenance = {}
                sources = provenance.get("sources", [provenance] if provenance else [])
                prior_user_turns = {
                    item.get("turn_id") for item in sources
                    if isinstance(item, dict) and item.get("method") == "user" and item.get("turn_id")
                }
                prior_user_evidence = any(
                    isinstance(item, dict) and item.get("method") == "user"
                    for item in sources
                )
                if prior_user_evidence and source_record["turn_id"] not in prior_user_turns:
                    confidence = 1.0
        self._bridge_fact_to_belief_graph(
            subj, target, relation, confidence, source_record
        )
        fact = {"source": subj, "target": target, "relation": relation}
        self._last_statement = dict(fact)
        self.awareness.record(subj, relation, target, method, self._current_user_text)
        u = getattr(self, "understanding", None)
        if u is not None:
            try:
                u.meanings.on_fact(subj, relation, target)    # сходство противоположностей
            except Exception as e:
                self.logger.error(f"[Значения] {e}")
        if u is not None and relation in ("IS_A", "HAS_DEFINITION") and not getattr(self, "_decomposing", False) \
                and method not in ("innate", "conceptnet", "import"):
            self._decomposing = True             # «маленькая собака» → это собака, и она маленькая
            try:
                u.meanings.on_definition(subj, relation, target, method)
            except Exception as e:
                self.logger.error(f"[Значения] {e}")
            finally:
                self._decomposing = False
            self._last_statement = dict(fact)
        if getattr(self, "levels", None) is not None:
            self.levels.tag(subj, relation, target, method)
        if (
            not evidence_already_recorded
            and getattr(self, "understanding", None) is not None
        ):
            self.understanding.on_learned(method)
        self.logger.info(f"[ОБУЧЕНИЕ] {subj} --{relation}--> {target}")
        return fact

    def _learn_negation(self, subj: str, relation: str, target: str, method: str,
                        confidence: float = None) -> dict:
        """Сохраняет отрицательное свидетельство, не стирая противоположное."""
        positive = relation[4:]
        existing = self.causal.get_edges(source=subj, target=target, relation=positive)
        confidence = USER_TEACH_CONFIDENCE if confidence is None else confidence
        self.causal.add_edge(
            subj, target, relation, confidence=confidence,
            evidence_id=getattr(self, "_current_turn_id", None),
        )
        # Не объявляю прежнее положительное знание ошибочным только из-за
        # нового отрицательного сообщения. Сохраняю оба свидетельства;
        # их совместимость оценивается при запросе, с учётом области действия.
        self.awareness.record(subj, relation, target, method, self._current_user_text)
        if getattr(self, "levels", None) is not None:
            self.levels.tag(subj, relation, target, method)
        fact = {
            "source": subj, "target": target, "relation": relation,
            "conflicts_with_existing": bool(existing),
        }
        self._last_statement = None
        self.logger.info(
            f"[ОБУЧЕНИЕ] {subj} --{relation}--> {target} "
            f"(противоположное свидетельство уже было: {bool(existing)})"
        )
        return fact

    def learn_basics(self) -> int:
        """Основа мира трёхлетки (data/core/world_basics.txt): обычные фразы, которые Эхо читает сама.
        Закладывается при первом запуске и заново — когда файл основы меняется (по его отпечатку)."""
        import hashlib
        path = os.path.join(PROJECT_ROOT, "data", "core", "world_basics.txt")
        if not os.path.exists(path) or os.environ.get("ECHO_SKIP_BASICS"):
            return 0          # тесты механизмов идут на чистой памяти (tests/conftest.py)
        with open(path, encoding="utf8") as f:
            text = f.read()
        mark = "world_basics:" + hashlib.sha1(text.encode("utf8")).hexdigest()[:12]
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key=?", (mark,)):
            return 0
        lines = [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]
        learned = 0
        self._teaching_by_ai, self._teach_method = True, "innate"
        try:
            for line in lines:
                self._current_user_text = f"основа мира: {line}"
                if self.generate_response(line.rstrip(".")) == "ok":
                    learned += 1
        finally:
            self._teaching_by_ai, self._teach_method = False, "ai_teacher"
            self._last_statement = None
        self.db.execute("UPDATE learning_journal SET created=1, updated=1 WHERE method='innate'")
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                        (mark, f"{learned}/{len(lines)}"))
        self.logger.info(f"[Основа мира] прочитала {learned} из {len(lines)} фраз")
        return learned

    def _tree_triples(self, text: str) -> list:
        """Тройки (кто, отношение, что) по синтаксическому дереву, без сохранения."""
        try:
            from speech import syntax
            if not syntax.available():
                return []
            if getattr(self, "_reader", None) is None:
                from speech.reader import Reader
                morph = self._get_morph_safe()
                if morph is None:
                    return []
                self._reader = Reader(morph)
            return self._reader.read(text)
        except Exception as e:
            self.logger.error(f"[Синтаксис] {e}")
            return []

    def _read_by_tree(self, text: str, method: str, confidence: float = None, triples: list = None) -> list:
        """Факты из предложения по синтаксическому дереву. Возвращает сохранённые факты."""
        if triples is None:
            triples = self._tree_triples(text)
        saved = []
        for s, rel, o in triples:
            if self._is_valid_fact(s, o):
                fact = self._learn_fact(s, rel, o, method=method, confidence=confidence)
                if fact:
                    saved.append(fact)
        return saved

    _RELATION_RU = {
        "IS_A": "— это", "HAS_DEFINITION": "— это", "HAS_PROPERTY": "имеет",
        "CAN_DO": "может", "CAUSES": "вызывает", "LOCATED_IN": "находится в",
        "LIKES": "любит", "HAS": "имеет", "HELPS": "помогает от", "MEANS": "означает",
        "ANSWER": "— в ответ:",
    }

    def _fact_to_text(self, fact: dict) -> str:
        u = getattr(self, "understanding", None)
        if u is not None:
            try:
                special = u.fact_text(fact)
                if special:
                    return special
            except Exception:
                pass
        if str(fact.get("relation", "")).startswith("NOT_"):
            positive = dict(fact, relation=fact["relation"][4:])
            text = self._fact_to_text(positive)
            for a, b_ in ((" — это ", " — не "), (" может ", " не может "), (" — ", " — не "), (" имеет ", " не имеет ")):
                if a in text:
                    return text.replace(a, b_, 1)
            return "неверно, что " + text
        rel = self._RELATION_RU.get(fact["relation"], fact["relation"])
        target = str(fact['target'])
        # «огонь — горячий», а не «огонь имеет горячий»
        if fact["relation"] == "HAS_PROPERTY" and " " not in target:
            morph = _get_morph()
            adj = morph.parse(target)[0] if morph else None
            if adj and {"ADJF", "ADJS"} & adj.tag.grammemes:
                rel = "—"
                noun = morph.parse(str(fact['source']))[0]
                want = {"plur"} if noun.tag.number == "plur" else {noun.tag.gender} if noun.tag.gender else set()
                agreed = adj.inflect(want | {"nomn"}) if want else None
                if agreed:
                    target = agreed.word
        return f"{fact['source']} {rel} {target}"

    @property
    def _teaching_by_ai(self) -> bool:
        return bool(getattr(self._teaching_mode_local, "enabled", False))

    @_teaching_by_ai.setter
    def _teaching_by_ai(self, enabled: bool):
        self._teaching_mode_local.enabled = bool(enabled)

    def set_teaching_mode(self, enabled: bool):
        """Устанавливает режим только для текущего потока обработки.

        Это сохраняет пакетное обучение от ИИ, но не позволяет его флагу
        перехватывать сообщения обычного чата в параллельном потоке.
        """
        self._teaching_by_ai = enabled

    def _trace(self, module: str, info: str = ""):
        if self.debug:
            print(f"[TRACE][{module}] {info}")

    # ─── Загрузка ядра и аксиом ─────────────────────────────────
    def _load_language_kernel(self):
        seed_path = os.path.join(PROJECT_ROOT, "data", "language_kernel.json")
        if not os.path.exists(seed_path):
            self.logger.warning("Language Kernel seed file не найден.")
            return
        try:
            with open(seed_path, "r", encoding="utf-8") as f:
                seed = json.load(f)
        except Exception as e:
            self.logger.error(f"Ошибка чтения Language Kernel seed: {e}")
            return
        new_node_count = len(seed.get("nodes", []))
        existing = self.db.fetchone(
            "SELECT COUNT(*) FROM graph_nodes WHERE provenance_source = 'tabula_rasa_language'"
        )
        existing_count = existing[0] if existing else 0
        if existing_count == new_node_count and existing_count > 0:
            self.logger.info(f"Language Kernel актуален ({existing_count} узлов).")
            return
        if existing_count > 0:
            self.logger.info(f"Language Kernel изменился ({existing_count} -> {new_node_count}). Обновляю...")
            self.db.execute("DELETE FROM graph_nodes WHERE provenance_source = 'tabula_rasa_language'")
            self.db.execute("DELETE FROM graph_edges WHERE provenance_source = 'tabula_rasa_language'")
        table_check = self.db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='graph_nodes'"
        )
        if not table_check:
            return
        nodes = seed.get("nodes", [])
        edges = seed.get("edges", [])
        for node in nodes:
            self.db.execute(
                """INSERT OR IGNORE INTO graph_nodes (node_id, node_type, payload, context_flags, provenance_source, lamport_tick, physical_time)
                   VALUES (?, ?, ?, 1, 'tabula_rasa_language', 0, 0)""",
                (node["id"], node["type"], json.dumps(node.get("payload", {})))
            )
        for edge in edges:
            self.db.execute(
                """INSERT OR IGNORE INTO graph_edges (source_node_id, target_node_id, relation_type, context_flags, provenance_source, confidence_score, lamport_tick)
                   VALUES (?, ?, ?, 1, 'tabula_rasa_language', 1.0, 0)""",
                (edge["source"], edge["target"], edge.get("relation", "defines"))
            )
        self.logger.info(f"Language Kernel загружен: {len(nodes)} узлов, {len(edges)} рёбер.")

    def _load_core_axioms(self):
        seed_path = os.path.join(PROJECT_ROOT, "data", "core_axioms.json")
        if not os.path.exists(seed_path):
            return
        existing = self.db.fetchone(
            "SELECT COUNT(*) FROM graph_nodes WHERE provenance_source = 'tabula_rasa_core'"
        )
        if existing and existing[0] > 0:
            self.logger.info("Core axioms уже загружены.")
            return
        try:
            with open(seed_path, "r", encoding="utf-8") as f:
                seed = json.load(f)
        except Exception as e:
            self.logger.error(f"Ошибка чтения core_axioms.json: {e}")
            return
        for axiom in seed.get("axioms", []):
            node_id = axiom["id"]
            payload = {"axiom": axiom["axiom"], "category": axiom["category"], "concepts": axiom["concepts"]}
            self.db.execute(
                """INSERT OR IGNORE INTO graph_nodes (node_id, node_type, payload, context_flags, provenance_source, lamport_tick, physical_time)
                   VALUES (?, 'axiom', ?, 1, 'tabula_rasa_core', 0, 0)""",
                (node_id, json.dumps(payload, ensure_ascii=False))
            )
        self.logger.info(f"Core axioms загружены: {len(seed.get('axioms', []))} аксиом.")

    def _load_imported_laws(self):
        """Однократно подгружает законы и факты, выгруженные из других веток Эхо
        (data/echo_alters_laws_import.json). Повторный запуск ничего не дублирует:
        законы уникальны по context, факты — по тексту. Свои законы с тем же
        context не перезаписываются."""
        seed_path = os.path.join(PROJECT_ROOT, "data", "echo_alters_laws_import.json")
        if not os.path.exists(seed_path):
            return
        try:
            with open(seed_path, "r", encoding="utf-8") as f:
                seed = json.load(f)
        except Exception as e:
            self.logger.error(f"Ошибка чтения echo_alters_laws_import.json: {e}")
            return
        provenance = seed.get("provenance", "imported")
        now = str(datetime.now())
        added_laws = 0
        for law in seed.get("laws", []):
            context = (law.get("context") or "").strip()
            wisdom = (law.get("actionable_wisdom") or "").strip()
            if not context or not wisdom:
                continue
            if self.db.fetchone("SELECT 1 FROM survival_matrix WHERE context = ?", (context,)):
                continue
            tags = list(law.get("tags", [])) + [f"source:{provenance}"]
            self.db.execute(
                "INSERT OR IGNORE INTO survival_matrix (context, core_essence, blind_spots, actionable_wisdom, "
                "confidence_score, failure_exceptions, tags, reflex_level, created) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (context, law.get("core_essence", ""), law.get("blind_spots", ""), wisdom,
                 float(law.get("confidence", 1.0)),
                 json.dumps(law.get("exceptions", []), ensure_ascii=False),
                 json.dumps(tags, ensure_ascii=False), now))
            added_laws += 1
        added_facts = 0
        for content in seed.get("facts", []):
            content = (content or "").strip()
            if len(content) < 3:
                continue
            if self.db.fetchone("SELECT 1 FROM learned_knowledge WHERE content = ?", (content,)):
                continue
            self.db.execute(
                "INSERT INTO learned_knowledge (knowledge_type, category, content, context, weight, uses, created) "
                "VALUES ('fact', ?, ?, '', 1.0, 0, ?)", (provenance, content, now))
            added_facts += 1
        if added_laws or added_facts:
            self.logger.info(f"Импорт из других веток Эхо: законов +{added_laws}, фактов +{added_facts}.")

    def _save_self_identity(self, name: str):
        self.db.execute(
            "INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('self_name', ?)",
            (name,)
        )
        self.state.personality.name = name
        self.confirmed_facts["self_identity"] = name

    def _load_persistent_state(self):
        self.db.execute("CREATE TABLE IF NOT EXISTS persistent_state (key TEXT PRIMARY KEY, value TEXT)")
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='self_name'")
        if row and row[0]:
            self.state.personality.name = row[0]
            self.confirmed_facts["self_identity"] = row[0]
            self.logger.info(f"Загружено self-имя из БД: {row[0]}")

    def get_self_name(self) -> Optional[str]:
        name = self.state.personality.name
        if name and name != "Эхо":
            return name
        return self.confirmed_facts.get("self_identity")

    def get_state_snapshot(self):
        return self.state.snapshot()

    def run_sleep_phase(self) -> str:
        """Сон: снимок выученного, уборка мусора, проверка памяти и поиск закономерностей.
        Возвращает отчёт для чата (с вопросом-обобщением, если он есть)."""
        self.logger.info("Запуск фазы сна...")
        try:
            self.memory.consolidate()
        except Exception as e:
            self.logger.error(f"Консолидация эпизодов во сне: {e}")
        try:
            event_result = self.levels.consolidate()
            self.logger.info(
                f"Консолидация событий: обобщено {event_result['generalized']}, "
                f"угасло {event_result['faded']}"
            )
        except Exception as e:
            self.logger.error(f"Консолидация событийной памяти во сне: {e}")
        # Теневой опыт должен проходить консолидацию во время сна:
        # повторяющиеся и расходящиеся свидетельства становятся открытыми
        # вопросами для дальнейшего осмысления, но не объявляются истиной.
        shadow_summary = None
        shadow = getattr(self, "shadow_learning", None)
        if shadow is not None:
            try:
                shadow_summary = shadow.consolidate_sleep_evidence()
                self.logger.info(
                    "[Сон/размышление] групп: %(groups)s, повторных: %(repeated)s, "
                    "расходящихся: %(divergent)s" % shadow_summary
                )
            except Exception as e:
                self.logger.error(f"Консолидация теневого опыта во сне: {e}")
        # Самомодель тоже должна осмысливать собственную историю:
        # повторяющиеся решения и подтверждённые/исправленные ответы дают
        # разные виды свидетельств, поэтому сохраняю их раздельно.
        self_reflection_summary = {"behavioral": 0, "outcomes": 0, "temporal": 0, "causal": 0, "followups": 0, "human_context": 0}
        self_model = getattr(self, "self_model", None)
        if self_model is not None:
            reflection_steps = (
                ("behavioral", self_model.reflect_on_self_history),
                ("outcomes", self_model.reflect_on_decision_patterns),
                ("temporal", self_model.reflect_on_temporal_observations),
                ("causal", self_model.reflect_on_causal_evidence),
                ("followups", self_model.collect_sleep_followups),
                ("human_context", self_model.integrate_self_history_replies),
            )
            for label, operation in reflection_steps:
                try:
                    self_reflection_summary[label] = len(operation() or [])
                except Exception as e:
                    self.logger.error(f"[Самомодель] этап {label} во сне: {e}")
        report = self.review.sleep()
        if shadow_summary and shadow_summary.get("groups"):
            report = (
                str(report).rstrip()
                + f" Сопоставила сохранённый опыт: групп {shadow_summary['groups']}, "
                + f"повторных свидетельств {shadow_summary['repeated']}, "
                + f"расхождений {shadow_summary['divergent']}. "
                + "Неразрешённые связи оставила гипотезами."
            )
        if any(self_reflection_summary.values()):
            report = (
                str(report).rstrip()
                + " Осмыслила собственную историю: "
                + f"повторяющиеся решения — {self_reflection_summary['behavioral']}, "
                + f"результаты ответов — {self_reflection_summary['outcomes']}, "
                + f"временные изменения и конфликты свидетельств — {self_reflection_summary['temporal']}, "
                + f"сопоставления с известными причинными связями — {self_reflection_summary['causal']}, "
                + f"отложенные проверки прогнозов — {self_reflection_summary['followups']}, "
                + f"пояснения собеседника, связанные с исходными вопросами, — {self_reflection_summary['human_context']}. "
                + "Пояснения сохранены как контекст, а не как автоматически подтверждённая истина."
            )
        try:
            self.understanding.affect.rest()
        except Exception:
            pass
        self.logger.info("Фаза сна завершена")
        return "[ПАМЯТЬ] " + report

    def process_knowledge_inbox(self) -> int:
        """Кристаллизация: тексты из knowledge_input → законы (через LM Studio)."""
        return self.crystallization.process_inbox()

    def process_proactive_queue(self) -> str:
        """Инициатива из понимания: спросить, как себя чувствует человек, которому было плохо,
        или о пробеле в знаниях по теме разговора. Нечего сказать — промолчать
        (раньше тут каждые 15 минут звучало случайное «Я анализирую свою цель…»)."""
        pulsed = False
        while not self.proactive_queue.empty():
            self.proactive_queue.get_nowait()
            pulsed = True
        if not pulsed:
            return ""
        # Временные обязательства важнее фоновой любознательности: наступившее напоминание должно попасть в ближайший…
        if not getattr(self, "_teaching_by_ai", False):
            clock = getattr(self, "time_sense", None)
            if clock is not None:
                try:
                    reminder = clock.take_due_reminder()
                    if reminder:
                        return "[НАПОМИНАНИЕ] " + reminder["description"]
                except Exception as e:
                    self.logger.error(f"[Время] не удалось выдать напоминание: {e}")
        # A proactive question must not interrupt a dialogue expectation or
        # immediately follow the user's last turn. The pulse is consumed here,
        # so a stale question cannot jump in after the answer has arrived.
        understanding = getattr(self, "understanding", None)
        if understanding is not None and getattr(understanding, "pending", None):
            return ""
        controller = getattr(self, "dialogue_controller", None)
        if controller is not None:
            try:
                if controller.has_pending_expectation():
                    return ""
            except Exception:
                pass
        last_user_activity = getattr(self, "_last_user_activity_at", 0.0)
        if last_user_activity and time.monotonic() - last_user_activity < 90.0:
            return ""
        # Сначала Эхо может вынести в разговор собственный вопрос о повторяющемся выборе, найденном при анализе её истории.
        if not getattr(self, "_teaching_by_ai", False):
            model = getattr(self, "self_model", None)
            if model is not None:
                try:
                    question = model.next_self_history_question()
                    if question:
                        return "[ВОПРОС ЭХО] " + question
                except Exception as e:
                    self.logger.error(
                        f"[Самомодель] не удалось задать вопрос о собственном опыте: {e}"
                    )
        # Открытый исследовательский вопрос может стать инициативой Эхо: формулировка сохраняется, чтобы следующий ответ…
        if not getattr(self, "_teaching_by_ai", False):
            shadow = getattr(self, "shadow_learning", None)
            if shadow is not None:
                try:
                    question = shadow.next_user_sleep_question(self)
                    if question:
                        return "[ВОПРОС ЭХО] " + question
                except Exception as e:
                    self.logger.error(
                        f"[Размышления сна] не удалось задать вопрос собеседнику: {e}"
                    )
        if getattr(self, "understanding", None) is None:
            return ""
        try:
            return self.understanding.initiative() or ""
        except Exception as e:
            self.logger.error(f"[Понимание] инициатива: {e}")
            return ""

    def normalize_short_text(self, text):
        t = text.lower().strip()
        t = re.sub(r"[^\w\s]", "", t, flags=re.UNICODE)
        return re.sub(r"\s+", " ", t).strip()

    def is_greeting(self, text):
        t = self.normalize_short_text(text)
        if not t or len(t) > 40:
            return False
        words = t.split()
        if len(words) > 5:
            return False
        first = words[0]
        return any(t == g or first == g or t.startswith(g + " ") for g in GREETING_MARKERS)

    def get_greeting_response(self):
        rows = self.db.fetchall(
            "SELECT content FROM learned_knowledge WHERE category = 'приветствие' ORDER BY weight DESC"
        )
        examples = [row[0] for row in rows if len(row[0]) < 80]
        return random.choice(examples) if examples else random.choice(["Привет.", "Здравствуй.", "Рада тебя видеть."])

    def _extract_unknown_words(self, text: str) -> list:
        words = re.findall(r"[А-Яа-яЁёA-Za-z-]+", text or "")
        content_words = self.pos_tagger.get_content_words(words)
        unknown = []
        seen = set()
        for word in content_words:
            clean = word.lower()
            lemma = self._lemmatize_word(clean)
            key = normalize(lemma)
            if len(key) < 3 or clean in STOP_WORDS or key in STOP_WORDS or key in seen:
                continue
            seen.add(key)
            if not self._is_known_word(clean):
                unknown.append(lemma)
        return unknown

    def _lemmatize_word(self, word: str) -> str:
        """Приводит слово к начальной форме с помощью pymorphy3."""
        try:
            morph = _get_morph()
            return morph.parse(word)[0].normal_form
        except Exception:
            return word

    def _bridge_fact_to_belief_graph(self, source: str, target: str,
                                     relation: str, confidence: float = 0.6,
                                     provenance: dict = None):
        if provenance is None:
            provenance = {"engine": "causal_graph_bridge", "method": "auto_sync"}

        if self._teaching_by_ai:
            weight = self.guardian.SOURCE_WEIGHTS.get("local_llm_teacher", 0.8)
            confidence = confidence * weight
            provenance = {**provenance, "engine": "local_llm_teacher", "method": provenance.get("method", "dialogue")}

        belief_dict = {
            "source": source, "target": target, "relation": relation,
            "confidence": confidence, "certainty_type": "inductive",
            "status": "created", "provenance": provenance,
        }
        result = self.belief_manager.receive(belief_dict, return_details=True)
        status = result["status"]
        self.logger.info(f"[МОСТ] {source} --{relation}--> {target} → статус: {status}")

        if status in ("active", "candidate") and result.get("edge_id"):
            new_edge_id = result["edge_id"]
            candidates = self.guardian.find_homonym_candidates(
                source, relation, target, confidence
            )
            if candidates:
                self.dialectic_engine.disambiguate(self.db, new_edge_id, candidates)
                self.logger.info(f"[МОСТ] Обнаружены омонимы, disambiguate вызван для {source}/{relation}")

        return status

    # ─── Основной цикл ответа ────────────────────────────────────
    def _init_dialogue_outbox(self):
        """Долговечный журнал входящих реплик и готовых ответов для GUI."""
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS dialogue_outbox (
                turn_id TEXT PRIMARY KEY,
                user_text TEXT NOT NULL,
                teaching_mode INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'queued',
                response TEXT,
                error_text TEXT,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                delivered_at REAL
            )
        """)
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_dialogue_outbox_status "
            "ON dialogue_outbox(status, created_at)"
        )

    def enqueue_dialogue_turn(self, user_text: str, teaching_mode: bool = False) -> str:
        """Сначала надёжно записывает реплику, затем возвращает её ID интерфейсу."""
        text = str(user_text or "").strip()
        if not text:
            raise ValueError("Пустую реплику нельзя поставить в очередь")
        turn_id = uuid.uuid4().hex
        now = time.time()
        self.db.execute(
            "INSERT INTO dialogue_outbox "
            "(turn_id, user_text, teaching_mode, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'queued', ?, ?)",
            (turn_id, text, int(bool(teaching_mode)), now, now),
        )
        return turn_id

    def recover_dialogue_turns(self):
        """Возвращает незавершённые ходы по порядку, не теряя уже готовые ответы."""
        now = time.time()
        # Если процесс оборвался во время генерации, повторяем ход.
        self.db.execute(
            "UPDATE dialogue_outbox SET status='queued', updated_at=? "
            "WHERE status='processing'",
            (now,),
        )
        rows = self.db.fetchall(
            "SELECT turn_id, user_text, teaching_mode, status, response "
            "FROM dialogue_outbox WHERE status IN ('queued', 'ready') "
            "ORDER BY created_at, rowid"
        )
        return [
            {
                "turn_id": row[0],
                "user_text": row[1],
                "teaching_mode": bool(row[2]),
                "status": row[3],
                "response": row[4],
            }
            for row in rows
        ]

    def process_dialogue_turn(self, turn_id: str) -> str:
        """Атомарно обрабатывает один ход в пределах экземпляра Echo."""
        with self._turn_lock:
            return self._process_dialogue_turn_locked(turn_id)

    def _process_dialogue_turn_locked(self, turn_id: str) -> str:
        """Генерирует ответ или возвращает уже сохранённый; ответ фиксируется до UI."""
        row = self.db.fetchone(
            "SELECT user_text, teaching_mode, status, response "
            "FROM dialogue_outbox WHERE turn_id=?",
            (turn_id,),
        )
        if row is None:
            raise KeyError(f"Диалоговый ход {turn_id} не найден")
        user_text, teaching_mode, status, saved_response = row
        if status in ("ready", "delivered"):
            return saved_response or "…"

        now = time.time()
        claimed = self.db.execute(
            "UPDATE dialogue_outbox SET status='processing', updated_at=? "
            "WHERE turn_id=? AND status='queued'",
            (now, turn_id),
        )
        if claimed.rowcount != 1:
            current = self.db.fetchone(
                "SELECT status, response FROM dialogue_outbox WHERE turn_id=?",
                (turn_id,),
            )
            if current and current[0] in ("ready", "delivered"):
                return current[1] or "…"
            raise RuntimeError(f"Диалоговый ход {turn_id} уже обрабатывается")
        error_text = None
        try:
            response = self.generate_response(
                user_text, teaching_mode=bool(teaching_mode), turn_id=turn_id
            )
            response = str(response or "…")
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            response = f"[ОШИБКА] Не удалось сформировать ответ: {error_text}"
            self.logger.error(
                f"[Диалог] Ошибка хода {turn_id}: {error_text}", exc_info=True
            )

        # Сохранение результата находится ВНЕ try генерации.
        save_error = None
        for attempt in range(3):
            try:
                self.db.execute(
                    "UPDATE dialogue_outbox SET status='ready', response=?, "
                    "error_text=?, updated_at=? WHERE turn_id=?",
                    (response, error_text, time.time(), turn_id),
                )
                save_error = None
                break
            except Exception as exc:
                save_error = exc
                if attempt < 2:
                    time.sleep(0.15 * (attempt + 1))
        if save_error is not None:
            # Нельзя выдавать результат за долговечно сохранённый: outbox остаётся
            # в processing и будет восстановлен как queued при следующем запуске.
            self.logger.error(
                f"[Диалог] Ответ {turn_id} не удалось закрепить в outbox "
                f"после 3 попыток: {save_error}",
                exc_info=True,
            )
            raise RuntimeError(
                f"Ответ сформирован, но не сохранён в очереди диалога: {save_error}"
            ) from save_error
        return response

    def acknowledge_dialogue_delivery(self, turn_id: str):
        """Отмечает ответ доставленным только после его вывода в окно."""
        now = time.time()
        self.db.execute(
            "UPDATE dialogue_outbox SET status='delivered', delivered_at=?, "
            "updated_at=? WHERE turn_id=? AND status='ready'",
            (now, now, turn_id),
        )

    def generate_response(
        self, user_text: str, teaching_mode: Optional[bool] = None,
        turn_id: Optional[str] = None
    ) -> str:
        """Обрабатывает один ход в явно заданном либо текущем режиме источника."""
        previous_mode = self._teaching_by_ai
        previous_turn_id = self._current_turn_id
        previous_user_text = self._current_user_text
        previous_statement_snapshot = getattr(self, "_turn_last_statement_before", None)
        if teaching_mode is not None:
            self._teaching_by_ai = teaching_mode
        try:
            # Общий когнитивный контекст хода защищён блокировкой.
            with self._turn_lock:
                response = self._generate_response_impl(user_text, turn_id=turn_id)
            # Снимок уже поставлен в очередь внутри Mind.finish(); здесь не дублируем реплику и не ждём фонового анализа.
            return response
        finally:
            self._current_turn_id = previous_turn_id
            self._current_user_text = previous_user_text
            self._turn_last_statement_before = previous_statement_snapshot
            self._teaching_by_ai = previous_mode

    def _generate_response_impl(
        self, user_text: str, turn_id: Optional[str] = None
    ) -> str:
        """Ход разговора целиком: разум отмечает реакцию на прошлое действие, потом
        понимание и ядро строят ответ, потом разум оценивает последствия, при
        необходимости обдумывает ответ и записывает действие в журнал."""
        # Стабильный ID на весь входящий ход: если один обработчик вызовется повторно, событие не будет записано второй раз.
        self._current_turn_id = str(turn_id or uuid.uuid4().hex)
        self._current_user_text = str(user_text or "").strip()
        self._last_user_activity_at = time.monotonic()
        self._last_episode_id = None
        # Снимок нужен, чтобы post() отличал факт текущего хода от _last_statement, оставшегося после предыдущего…
        self._turn_last_statement_before = self._last_statement
        mind = getattr(self, "mind", None)
        if mind is None or self._teaching_by_ai:
            response = self._understand_and_respond(user_text)
            u = getattr(self, "understanding", None)
            if u is not None:
                try:
                    u.meanings.flush()             # определения → смысл (после ответа)
                except Exception as e:
                    self.logger.error(f"[Значения] {e}")
            episode_id = getattr(self, "_last_episode_id", None)
            if episode_id is not None:
                try:
                    episodic = getattr(self.memory, "episodic", None)
                    if episodic is not None:
                        episodic.finalize_episode(episode_id, response)
                except Exception as e:
                    self.logger.error(f"[Автобиография] итог ответа без Mind не закреплён: {e}")
            self._last_episode_id = None
            return response
        # Ответ на вопрос Эхо о незнакомом слове должен попасть в PendingTeach.
        if self.dialogue_controller.pending_teach.is_active():
            response = self._understand_and_respond(user_text)
            u = getattr(self, "understanding", None)
            if u is not None:
                try:
                    u.meanings.flush()             # определения → смысл (после ответа)
                except Exception as e:
                    self.logger.error(f"[Значения] {e}")
            episode_id = getattr(self, "_last_episode_id", None)
            if episode_id is not None:
                try:
                    episodic = getattr(self.memory, "episodic", None)
                    if episodic is not None:
                        episodic.finalize_episode(episode_id, response)
                except Exception as e:
                    self.logger.error(f"[Автобиография] итог ответа обучения не закреплён: {e}")
            self._last_episode_id = None
            return response
        # Запоминаем кандидата до ранней реакции Mind, чтобы она не скрыла неизвестную лексику от механизма обучения.
        unknown_word = self._find_unknown_word(user_text)
        try:
            mind.begin(user_text)
            early = mind.perceive(user_text)
            # Вопросы о собственных действиях Эхо должны попадать в её рефлексию, а не теряться среди обычных вопросов к базе…
            if early is None:
                reflection_frame = mind._frame(user_text)
                early = mind.reflect(reflection_frame, user_text)
        except Exception as e:
            self.logger.error(f"[Разум] perceive/reflect: {e}", exc_info=True)
            early = None
        if early:
            # Даже ранний ответ Mind не должен терять обнаруженную новую лексику.
            if unknown_word:
                early = self._append_unknown_word_question(user_text, early, unknown_word)
            # Mind может ответить до основного речевого конвейера; участники этой реплики всё равно должны попасть в краткий…
            try:
                if self.understanding is not None:
                    self.understanding.observe_dialogue_context(user_text)
            except Exception as e:
                self.logger.debug(f"[Контекст диалога] ранний ответ Mind: {e}")
            # Ранний ответ не должен отменять обычное обучение из самой реплики.
            # Тихий проход сохраняет только утверждения и события, не подменяя
            # уже выбранный Mind ответ и не обрабатывая вопросы второй раз.
            try:
                if self.understanding is not None and not self._teaching_by_ai:
                    self.understanding.handle(user_text, learn_only=True)
            except Exception as e:
                self.logger.debug(f"[Обучение] тихий проход после раннего ответа Mind: {e}")
            # Ранний ответ Mind проходит через тот же журнал эпизодов и автобиографический индекс, что и обычный ответ.
            self._remember_episode(user_text, early, None, "MIND_EARLY")
            # Ранний ответ Mind тоже завершает ход диалога: синхронизируем историю и тему Understanding так же, как на…
            response = early
        else:
            response = self._understand_and_respond(
                user_text, unknown_word=unknown_word, defer_post=True
            )
        u = getattr(self, "understanding", None)
        if u is not None:
            try:
                notes = u.meanings.flush()         # определения → смысл (после ответа)
                if notes and response:
                    response = response.rstrip() + " " + " ".join(notes)
            except Exception as e:
                self.logger.error(f"[Значения] {e}")
        # Mind.finish очищает ссылку на последний эпизод, поэтому сохраняю её
        # до завершения раздумья и связываю с реально выданной формулировкой.
        episode_id = getattr(self, "_last_episode_id", None)
        try:
            final_response = mind.finish(user_text, response)
        except Exception as e:
            self.logger.error(f"[Разум] finish: {e}", exc_info=True)
            mind.current = None
            final_response = response
        if episode_id is not None:
            try:
                episodic = getattr(self.memory, "episodic", None)
                if episodic is not None:
                    episodic.finalize_episode(episode_id, final_response)
            except Exception as e:
                self.logger.error(f"[Автобиография] итог ответа не закреплён: {e}")
        self._last_episode_id = None
        # История должна содержать именно ту формулировку, которую увидел собеседник, уже после всех изменений Mind.
        self._safe_post(user_text, final_response)
        return final_response

    def _note(self, mechanism: str, claims=None, detail: str = ""):
        mind = getattr(self, "mind", None)
        if mind is not None:
            mind.note(mechanism, claims, detail)

    def _understand_and_respond(
        self, user_text: str, unknown_word: str = None, defer_post: bool = False
    ) -> str:
        """Сначала понять реплику, затем ответить; неизвестные слова не теряются,
        даже если основной речевой разбор успешно обработал предложение."""
        u = getattr(self, "understanding", None)
        if self._teaching_by_ai or u is None:
            return self._respond(user_text)
        # Ответ на вопрос о неизвестном слове сначала проходит через
        # механизм активного обучения, а не теряется в общем семантическом разборе.
        pending_teach = self.dialogue_controller.pending_teach
        if pending_teach.is_active():
            self._current_user_text = user_text.strip()
            try:
                act = self.episode_builder.speech_act.classify(user_text)
                teaching_reply = pending_teach.handle_response(user_text, act)
            except Exception as e:
                self.logger.debug(f"[DUL] Обработка объяснения слова: {e}")
                teaching_reply = None
            if teaching_reply is not None:
                self._remember_episode(user_text, teaching_reply, None, "ACTIVE_LEARNING")
                if not defer_post:
                    self._safe_post(user_text, teaching_reply)
                return teaching_reply
        if unknown_word is None:
            unknown_word = self._find_unknown_word(user_text)
        self._current_user_text = user_text.strip()
        # ── Повседневные и прикладные речевые модули ядра ──
        # Законы природы, быт (время, чувства, своё тело, умения), сказки и цвета,
        # положение вещей в мире, счёт. Отвечают строго символьным путём (без LLM)
        # и, если ответили, завершают ход до общего семантического разбора.
        calc = None
        try:
            if getattr(self, "physics", None) is None:
                from speech.physics import Physics
                self.physics = Physics(self.db)
            calc = self.physics.answer(user_text) if self.physics.looks_like(user_text) else None
            if not calc:
                calc = self.physics.learn_body(user_text)
        except Exception as e:
            self.logger.error(f"[Законы] {e}")
            calc = None
        daily = None
        if not calc:
            try:
                if getattr(self, "everyday", None) is None:
                    from speech.everyday import Everyday
                    self.everyday = Everyday(self._get_morph_safe())
                    if u is not None:
                        self.everyday.who_can = lambda v: u._in(v, "CAN_DO")
                daily = self.everyday.answer(user_text)
                if not daily and u is not None:
                    if getattr(self, "story", None) is None:
                        from speech.story import Story
                        self.story = Story(u, self._get_morph_safe())
                    daily = self.story.answer(user_text)
                if not daily:
                    self.everyday.notice_event(user_text)
            except Exception as e:
                self.logger.error(f"[Повседневное] {e}")
                daily = None
        placed = None
        if not calc and not daily:
            try:
                if getattr(self, "world_state", None) is None:
                    from memory.world_state import WorldState
                    self.world_state = WorldState(self._get_morph_safe())
                placed = self.world_state.answer(user_text) or self.world_state.listen(user_text)
            except Exception as e:
                self.logger.error(f"[Мир сейчас] {e}")
                placed = None
        counted = None
        if not calc and not daily and not placed:
            try:
                if getattr(self, "counting", None) is None:
                    from speech.counting import Counting
                    self.counting = Counting(self._get_morph_safe())
                who = str(getattr(u, "user_name", "") or "").strip() or "собеседник"
                counted = self.counting.answer(user_text, who) or self.counting.listen(user_text, who)
            except Exception as e:
                self.logger.error(f"[Счёт] {e}")
                counted = None
        if calc:
            self._note("laws")
            module_response = "[ЗАКОНЫ] " + calc
        elif daily:
            self._note("everyday")
            module_response = "[ПОНИМАНИЕ] " + daily
        elif placed:
            self._note("world_state")
            module_response = "[МИР] " + placed
        elif counted:
            self._note("counting")
            module_response = "[СЧЁТ] " + counted
        else:
            module_response = None
        if module_response is not None:
            self._remember_episode(user_text, module_response, {"importance": 0.6}, "EVERYDAY")
            if not defer_post:
                self._safe_post(user_text, module_response)
            return module_response
        pending_before = getattr(u, "pending", None)
        text = u.resolve(user_text)
        try:
            reply, rest = u.handle(text)
            if reply and pending_before:
                mind = getattr(self, "mind", None)
                if mind is not None and mind.current is not None:
                    mind.current.decision["pending_dialogue_response"] = True
        except Exception as e:
            self.logger.error(f"[Понимание] {e}", exc_info=True)
            reply, rest = None, None
        if reply and not rest:
            # A reply consumed by an open dialogue question is already being
            # interpreted in that context. Do not tack on a vocabulary prompt
            # for an incidental word from the answer (for example «весь день»).
            if unknown_word and not pending_before:
                reply = self._append_unknown_word_question(user_text, reply, unknown_word)
            # Обычный ответ Understanding также должен попасть в автобиографию, а не только в эпизодическую память.
            self._remember_episode(user_text, reply, {"importance": 0.6}, "UNDERSTANDING")
            if not defer_post:
                self._safe_post(text, reply)
            return reply
        # Не склеиваем необработанные предложения обратно в одну реплику: иначе речевой акт первого предложения может…
        fallback_texts = [
            part.strip() for part in re.split(r"(?<=[.!?;])\s+", rest or text)
            if part.strip()
        ]
        fallback_replies = []
        previous_turn_id = self._current_turn_id
        previous_defer_episodes = getattr(self, "_defer_episode_recording", False)
        previous_deferred_frames = getattr(self, "_deferred_episode_frames", None)
        if not previous_defer_episodes:
            self._deferred_episode_frames = []
        self._defer_episode_recording = True
        self._defer_unknown_word_prompt = bool(unknown_word)
        try:
            for index, fallback_text in enumerate(fallback_texts, 1):
                # Каждый фрагмент получает собственный ключ доказательства:
                # иначе разные события одного сообщения схлопнутся в одну запись.
                if previous_turn_id:
                    self._current_turn_id = f"{previous_turn_id}:fragment:{index}"
                try:
                    fallback_response = self._respond(fallback_text)
                finally:
                    self._current_turn_id = previous_turn_id
                # Mind заранее собрал смысловой кандидат ответа.
                mind = getattr(self, "mind", None)
                if mind is not None:
                    try:
                        response_frame = u.sem.parser.parse(u.resolve(fallback_text))
                        # Резервный фрагмент — отдельная смысловая часть.
                        # Не используем для него план последней части,
                        # обработанной Understanding: он может относиться к другой мысли.
                        has_semantic_structure = any((
                            getattr(response_frame, "pred", None),
                            getattr(response_frame, "xcomp", None),
                            getattr(response_frame, "nominal", None),
                            getattr(response_frame, "nominal_properties", None),
                            getattr(response_frame, "adjuncts", None),
                            getattr(response_frame, "adj", None),
                            getattr(response_frame, "wh", None),
                            getattr(response_frame, "act", None) in ("question", "command"),
                        ))
                        # Пустой Frame не даёт оснований строить мысль за пользователя.
                        # В таком случае оставляем ответ резервного ядра и честную
                        # морфологическую просьбу уточнить реплику.
                        if has_semantic_structure:
                            mind.prepare_clause_response(response_frame, fallback_text)
                            fallback_response = mind.shape_learning_reply(
                                response_frame, fallback_text, fallback_response
                            )
                    except Exception as e:
                        self.logger.debug(f"[Разум] выражение мысли в ответе: {e}")
                try:
                    fallback_response = u.repair(fallback_text, fallback_response)
                except Exception as e:
                    self.logger.error(f"[Понимание] repair: {e}")
                fallback_replies.append(fallback_response)
        finally:
            self._current_turn_id = previous_turn_id
            self._defer_episode_recording = previous_defer_episodes
            if previous_defer_episodes:
                self._deferred_episode_frames = previous_deferred_frames
            self._defer_unknown_word_prompt = False
        response = " ".join(fallback_replies)
        if reply:
            body = response.split("]", 1)[1].strip() if response.startswith("[") and "]" in response[:16] else response
            response = reply + (" " + body if body else "")
        if unknown_word:
            response = self._append_unknown_word_question(user_text, response, unknown_word)
        # Необработанные Understanding фрагменты тоже завершаются реальным ответом и должны иметь собственную запись в…
        self._remember_episode(user_text, response, {"importance": 0.6}, "UNDERSTANDING_FALLBACK")
        if not defer_post:
            self._safe_post(text, response)
        return response

    def _append_unknown_word_question(self, user_text: str, response: str, word: str) -> str:
        """Сохраняет обычный ответ и отдельно предлагает объяснить новое слово."""
        concept = self._canonical_concept(word)
        if not concept:
            return response

        pending = self.dialogue_controller.pending_teach
        if pending.is_active() or self._is_known_word(concept):
            return response

        # Вопрос не заменяет ответ и не переводит весь диалог в режим урока.
        # Следующая реплика принимается как объяснение только при смысловом
        # совпадении с этим понятием; вопрос отменяет ожидание, другая тема
        # продолжает обычную обработку и не считается объяснением.
        pending.start_teaching(concept)
        prompt = f"Кстати, я пока не знаю, что означает «{concept}». Объяснишь?"
        return f"{response.rstrip()} {prompt}".strip() if response else prompt

    def _safe_post(self, text: str, response: str):
        try:
            self.understanding.post(text, response)
        except Exception as e:
            self.logger.error(f"[Понимание] post: {e}")

    def _respond(self, user_text: str) -> str:
        self._trace("generate_response", f"input: {user_text[:80]}")
        self._current_user_text = user_text.strip()

        skill_name, skill_args = self.skills.parse_command(user_text)
        if skill_name:
            return self.skills.execute(skill_name, skill_args, self.gui_callbacks)

        inp = user_text.strip().lower()
        self.reasoning_trace.append(f"Input: {inp}")

        if inp.startswith('?-'):
            return self.prolog.query_string(inp[2:].strip())
        if inp == 'экспорт графа':
            path = self.causal.export_to_json("causal_graph_export.json")
            return f"Граф экспортирован в {path}"
        if inp == 'внутренний монолог':
            return self.internal_monologue()
        if inp in ('консолидация', 'проверка памяти', 'проверь память'):
            return "[ПАМЯТЬ] " + self.review.review()
        if inp in ('концепты', 'концепт', 'обобщения', 'обобщение', 'обобщи'):
            question = self.review.generalize()
            return "[ВЫВОД] " + (question or "Пока не вижу закономерностей. Мне нужно хотя бы два примера "
                                 "из одной категории с общим свойством и без исключений — например: "
                                 "«Собака — млекопитающее», «Кошка — млекопитающее», «Собака теплокровная», "
                                 "«Кошка теплокровная».")
        if inp in ('сон', 'спи', 'поспи'):
            return self.run_sleep_phase()
        if inp.startswith('научи:'):
            parts = inp[6:].split('-', 1)
            if len(parts) == 2:
                name, aff = parts[0].strip(), parts[1].strip()
                self.dialogue_controller.pending_teach.cancel()
                self.causal.add_edge(name, aff, relation='enables', confidence=0.7)
                self.hypothesis_engine.add_observation(name, aff, 'enables')
                fact = self._learn_fact(name, "CAN_DO", aff, method="command")
                response = (f"Хорошо: {fact['source']} может {fact['target']}."
                            if fact else "Не получилось сохранить. Формат: научи: птица - летать")
                self._remember_episode(user_text, response, None, "TEACHING_COMMAND")
                return response

        # Имя собеседника — помним между сессиями
        user_name_reply = self._handle_user_name(user_text)
        if user_name_reply:
            self._remember_episode(user_text, user_name_reply, None, "USER_NAME")
            return user_name_reply
        if inp.startswith('почему'):
            target = inp[6:].strip()
            causes = self.causal.get_causes(target)
            if causes:
                items = [c['cause'] for c in causes[:3]]
                return f"Возможные причины {target}: {', '.join(items)}"
            return f"Пока не знаю, почему {target}."
        if inp.startswith('что будет, если'):
            action = inp[13:].strip()
            cons = self.causal.get_consequences(action)
            if cons:
                items = [f"{c['consequence']} (вероятность {c['confidence']:.2f})" for c in cons[:3]]
                return f"Если {action}, то возможно: {', '.join(items)}"
            return f"Не знаю, что будет, если {action}."

        if inp.startswith('если') and 'то' in inp:
            premise = inp[5:].strip()
            if ' то ' in premise:
                premise = premise.split(' то ')[0].strip()
            elif premise.endswith(' то'):
                premise = premise[:-3].strip()
            premise = premise.rstrip(',').strip()
            conclusion = self.syllogism.solve(premise)
            facts = self.syllogism.extract_facts(premise)
            self.logger.info(f"[DEBUG] Extracted facts: {facts}")
            for fact in facts:
                try:
                    self.prolog.assert_fact(fact['predicate'], fact['arg1'], fact['arg2'])
                    self._bridge_fact_to_belief_graph(
                        fact['arg1'], fact['arg2'], fact['predicate'], 0.8,
                        {"engine": "syllogism_engine", "method": "deduction"}
                    )
                except Exception as e:
                    self.logger.error(f"[FAIL] Could not save fact to Prolog: {e}", exc_info=True)
            if conclusion:
                return f"Из этого следует: {conclusion}"
            return "Не удалось сделать вывод из посылок."

        if inp in ('умница', 'отлично', 'молодец', 'хорошо'):
            self.autonomy_index = min(1.0, self.autonomy_index + 0.1)
            return f"Спасибо! Автономность: {self.autonomy_index:.2f}." + (" Но я сохраняю скепсис." if self.autonomy_index > 0.7 else "")
        if inp in ('плохо', 'глупо', 'дурак', 'дура'):
            self.autonomy_index = max(0.0, self.autonomy_index - 0.1)
            return "Я учту это."

        safety_msg = self.safety.evaluate_and_advise(user_text)
        if safety_msg:
            return f"[СОВЕТНИК] {safety_msg}"
        if self.safety.check_defense_threat(user_text, self.embedder):
            return self.safety.activate_lockdown()
        if self.safety.is_in_lockdown():
            return "[ЗАЩИТА] Я нахожусь в режиме защиты."

        # ═════════════════════════════════════════════════════════
        # Режим обучения от ИИ — ПАКЕТНОЕ извлечение фактов
        # ═════════════════════════════════════════════════════════
        if self._teaching_by_ai:
            # кто учит: ИИ-учитель (по умолчанию) или основа мира при рождении (method="innate")
            teach_conf = AI_TEACH_CONFIDENCE if self._teach_method == "ai_teacher" else 0.9
            causal = False
            if getattr(self, "understanding", None) is not None and re.search(
                    r"\b(от|из-за|при|потому что|если|когда|вызыва\w+|приводит|приводят|да[ёе]т|дают|помога\w+)\b",
                    user_text.lower()):
                try:
                    causal = self.understanding.learn_causal(user_text, method=self._teach_method)
                except Exception as e:
                    self.logger.error(f"[Понимание] причина от учителя: {e}")
            if causal:
                return "ok"
            u = getattr(self, "understanding", None)
            if u is not None:          # значения слов от учителя: «огромный значит очень большой»
                u.meanings.method = self._teach_method
                try:
                    if u.meanings.learn_statement(user_text):
                        return "ok"
                except Exception as e:
                    self.logger.error(f"[Значения] от учителя: {e}")
                finally:
                    u.meanings.method = "statement"
            # Чтение по синтаксическому дереву (speech/reader.py) — общий механизм; шаблоны — запасной путь
            if self._read_by_tree(user_text, method=self._teach_method, confidence=teach_conf):
                return "ok"
            facts = self.knowledge_extractor.extract_all(user_text)
            if facts:
                for fact in facts:
                    if self._is_valid_fact(fact["subject"], fact["object"]):
                        self._last_statement = {
                            "source": fact["subject"],
                            "target": fact["object"],
                            "relation": fact["relation"],
                        }
                        # Тот же путь, что и обучение от человека (нормальные формы, журнал), но с пониженным доверием и пометкой…
                        self._learn_fact(fact["subject"], fact["relation"], fact["object"],
                                         method=self._teach_method, confidence=teach_conf)
            return "ok" if facts else ""

        active_goals = self.goals_v2.get_active_goals()
        self.skill_layer.activate({"user_text": user_text, "goals": [g.description for g in active_goals]})

        # Ожидание (например, подтверждение имени) нужно проверить ДО build(): build() сам сбрасывает ожидание, получив…
        had_expectation = self.dialogue_controller.has_pending_expectation()

        episode = self.episode_builder.build(user_text)
        act = episode.get("speech_act", "UNKNOWN")
        focus = episode.get("listener", "OBJECT")
        self._trace("DUL", f"act={act}, focus={focus}")

        # Сначала диалоговый домен (ожидания и активное обучение слову).
        dialogue_response = self.dialogue_controller.handle_dialogue(
            user_text, episode, act, had_expectation
        )
        if dialogue_response is not None:
            self._note("dialogue")
            self._remember_episode(user_text, dialogue_response, None, act)
            return dialogue_response

        frame = self._extract_and_link_frame(user_text, act)

        if not self._teaching_by_ai and self.review.pending:
            answer = self.review.handle_answer(user_text, FEEDBACK_POSITIVE, FEEDBACK_NEGATIVE)
            if answer:
                self._remember_episode(user_text, answer, frame, act)
                return answer

        if not self._teaching_by_ai:
            feedback_response = self._handle_feedback(user_text)
            if feedback_response:
                self._note("feedback")
                self._trace("Feedback", f"processed: {user_text}")
                self._remember_episode(user_text, feedback_response, frame, act)
                return feedback_response

        # Пользователь даёт Эхо имя («Тебя зовут Лира») — просим подтвердить
        if act == "TEACHING" and self.dialogue_controller.has_pending_expectation():
            pending = self.dialogue_state.pending_belief or {}
            if pending.get("concept") == "self_identity" and pending.get("value"):
                response = f"[DUL] Правильно ли я поняла: меня зовут {pending['value']}? (да/нет)"
                self._remember_episode(user_text, response, frame, act)
                return response

        # Приветствие — до поиска фактов, иначе «Доброе утро» уходит в граф к слову «добрый»
        if self.is_greeting(user_text) and len(user_text.split()) <= 3:
            self._note("social")
            response = f"[{self.state.cognitive.mode.upper()}] {self.get_greeting_response()}"
            self._remember_episode(user_text, response, frame, act)
            return response

        # Метапамять: что запомнила, откуда знаю, чего не знаю, сколько знаю
        meta = self.awareness.handle(user_text)
        if meta:
            self._note("metamemory")
            response = f"[ПАМЯТЬ] {meta}"
            self._remember_episode(user_text, response, frame, act)
            return response

        # Извлечение знания не должно подменять собой разговор.
        # Сохраняем понятные утверждения, но продолжаем обычную маршрутизацию
        # ответа: одна реплика может одновременно сообщать факт и развивать диалог.
        if (not user_text.strip().endswith("?")
            and act not in ("QUESTION", "REFLECTION")):
            saved = []
            for extracted in self.knowledge_extractor.extract_all(user_text):
                fact = self._learn_fact(extracted["subject"], extracted["relation"],
                                        extracted["object"], method="user")
                if fact:
                    saved.append(fact)
            if saved:
                negatives = [f for f in saved if f["relation"].startswith("NOT_")]
                positives = [f for f in saved if not f["relation"].startswith("NOT_")]
                parts = []
                if positives:
                    self._last_statement = dict(positives[0])
                    parts.append("Я запомнила: " + "; ".join(
                        self._fact_to_text(f) for f in positives) + ".")
                for f in negatives:
                    parts.append(f"Поняла и запомнила: {self._fact_to_text(f)}.")
                response = "[DUL] " + " ".join(parts)
                self._note(
                    "learning",
                    detail=f"Извлечено и сохранено утверждений: {len(saved)}",
                )
                self._remember_episode(user_text, response, frame, "TEACHING")
                return response

        identity_markers = ["зовут", "имя", "кто ты", "ты кто", "твоё имя", "твое имя",
                            "как тебя", "ты кто такая", "кто ты такой", "представься", "назови себя"]
        if any(m in user_text.lower() for m in identity_markers) and act in ("QUESTION", "TEACHING"):
            name = self.state.personality.name
            identity = self.confirmed_facts.get("self_identity")
            current_name = name if name and name != "Эхо" else identity

            lower_q = user_text.lower().strip()
            asked_name = None
            for marker in ["зовут", "имя"]:
                if marker in lower_q:
                    after = lower_q.split(marker, 1)[-1].strip().lstrip(" -:«»\"'").rstrip("?.,!;:")
                    if after and len(after.split()) <= 2:
                        asked_name = after
                        break
                    else:
                        break

            if asked_name and not current_name:
                return f"Я пока не знаю своего имени. Хочешь научить?"
            if asked_name and current_name:
                if asked_name.lower() == current_name.lower():
                    return "Да."
                else:
                    return f"Нет, меня зовут {current_name}."
            if current_name and not asked_name and user_text.strip().lower().startswith(("как", "кто", "что")):
                return f"[DUL] Меня зовут {current_name}."
            self._trace("Router", "identity question, no name set")

        # Вопросы с рассуждением: «Кто умеет плавать?», «Кит дышит воздухом?»
        if user_text.strip().endswith("?") or act == "QUESTION":
            reasoned = self.awareness.answer_reverse(user_text) or self.awareness.answer_yes_no(user_text)
            if reasoned:
                response = f"[ВЫВОД] {reasoned}"
                self._remember_episode(user_text, response, frame, act)
                return response

        # Поиск фактов с лемматизацией запроса
        content_words = self.pos_tagger.get_content_words(user_text.split())
        if content_words:
            for word in content_words[:3]:
                word_clean = word.strip(".,!?():;\"'-")
                if word_clean.lower() in STOP_WORDS:
                    continue
                # Лемматизируем слово для поиска
                lemma = self._lemmatize_word(word_clean)
                answer = self._build_answer_from_facts(lemma)
                if answer:
                    self._note("fact_lookup", detail=lemma)
                    state_snap = self.get_state_snapshot()
                    answer = self.system2.style_engine.apply(answer, state_snap, "FACTUAL")
                    response = f"[{self.state.cognitive.mode.upper()}] {answer}"
                    self._remember_episode(user_text, response, frame, act)
                    result = self.memory.query(lemma, query_type="fact")
                    if result and result.get("facts"):
                        last_fact = result["facts"][0]
                        self._last_statement = {
                            "source": last_fact.get("source", ""),
                            "target": last_fact.get("target", ""),
                            "relation": last_fact.get("relation", ""),
                        }
                    return response

        if act == "QUESTION" or user_text.strip().endswith("?"):
            inference_result = self._try_inference(user_text)
            if inference_result:
                self._note("induction")
                self._trace("Inference", "logical conclusion reached")
                response = inference_result
                self._remember_episode(user_text, response, frame, act)
                return response

        scores = self.router.classify(user_text)
        sources = self.router.select_sources(scores)
        dominant_intent = max(scores, key=scores.get)
        self._trace("Router", f"sources={sources}, dominant={dominant_intent}")

        if "safety" in sources:
            return "[СОВЕТНИК] Обнаружен критический запрос. Пожалуйста, обратитесь к специалисту."
        if "template" in sources and self.is_greeting(user_text):
            greeting = self.get_greeting_response()
            return f"[{self.state.cognitive.mode.upper()}] {greeting}"
        # Слабая классификация в template не превращает произвольную реплику
        # в приветствие: при отсутствии распознанного речевого акта продолжаем
        # обычный путь и доходим до содержательного/уточняющего ответа.
        if "memory" in sources:
            recalled = self._recall_episodes(user_text)
            if recalled:
                response = f"[{self.state.cognitive.mode.upper()}] {recalled}"
                self._remember_episode(user_text, response, frame, act)
                return response
            return f"[{self.state.cognitive.mode.upper()}] Я помню наш разговор, но не нашла в нём ничего про это."

        # _semantic_search только для запросов с маркерами "почему/закон"
        search_result = None
        if any(word in user_text.lower() for word in ["почему", "закон", "правило", "мудрость"]):
            if "knowledge_base" in sources or "causal_graph" in sources:
                search_result = self._semantic_search(user_text)

        frame_is_empty = not (frame and (frame.get("action") or (frame.get("actor") and frame.get("object"))))
        if (frame_is_empty and not self.is_greeting(user_text) and not search_result
                and not getattr(self, "_defer_unknown_word_prompt", False)):
            unknown = self._find_unknown_word(user_text)
            if unknown:
                # Если смысл реплики не удалось восстановить, просим контекст, но не превращаем обычный разговор в урок с…
                response = (
                    f"[{self.state.cognitive.mode.upper()}] "
                    f"Я пока не уловила, что означает «{unknown}» именно здесь. "
                    "Можешь пояснить, что ты имеешь в виду?"
                )
                self._remember_episode(user_text, response, frame, act)
                return response

        if not search_result:
            recalled = self._recall_episodes(user_text) if re.search(r"помнишь|вспомни|говорил", user_text.lower()) else None
            if recalled:
                response = f"[{self.state.cognitive.mode.upper()}] {recalled}"
                self._remember_episode(user_text, response, frame, act)
                return response
            # Отсутствие найденного факта или неполный Frame не означают,
            # что разговор нужно завершать отказом от понимания. Берём предмет
            # реплики из морфологически выделенных смысловых слов и учитываем,
            # отвечает ли человек на мой предыдущий вопрос.
            mind = getattr(self, "mind", None)
            plan = getattr(mind, "response_plan", {}) or {}
            dialogue_link = plan.get("dialogue_link") or {}
            try:
                content_words = self.pos_tagger.get_content_words(user_text.split())
            except Exception:
                content_words = []
            topics = []
            for word in content_words or []:
                lemma = self._lemmatize_word(str(word).strip(".,!?():;\"'-"))
                if lemma and lemma not in topics:
                    topics.append(lemma)
                if len(topics) >= 3:
                    break

            if (dialogue_link.get("kind") == "answer_to_echo_question"
                    and dialogue_link.get("answer_polarity")):
                polarity = (
                    "утвердительно"
                    if dialogue_link.get("answer_polarity") == "affirmative"
                    else "отрицательно"
                )
                response_body = (
                    f"Поняла, ты ответил {polarity} на мой вопрос. "
                    "Если я неверно поняла сам вопрос, поправь меня."
                )
            elif dialogue_link.get("kind") == "answer_to_echo_question":
                response_body = (
                    "Похоже, ты отвечаешь на мой предыдущий вопрос. "
                    + (f"Я выделила в твоём ответе: {', '.join(topics)}. " if topics else "")
                    + "Хочу продолжить именно эту мысль. "
                    "Расскажи, что считаешь здесь самым важным."
                )
            elif topics:
                response_body = (
                    f"Ты затронул тему: {', '.join(topics)}. "
                    "Я пока не нашла в памяти готового ответа, но это не мешает нам её обсудить. "
                    "С чего ты предлагаешь начать?"
                )
            else:
                response_body = (
                    "Я остаюсь в разговоре. Не хочу приписывать твоим словам смысл, "
                    "которого пока не восстановила. Продолжай мысль — я буду опираться "
                    "на то, что уже удалось понять."
                )
            self._note("dialogue", detail="open_conversation_fallback")
            response = f"[{self.state.cognitive.mode.upper()}] {response_body}"
            self._remember_episode(user_text, response, frame, act)
            return response

        response_body = self.speech_engine.compose(user_text, search_result)
        state_snap = self.get_state_snapshot()
        response_body = self.system2.style_engine.apply(response_body, state_snap, dominant_intent)
        if len(response_body) > MAX_RESPONSE_LENGTH:
            response_body = response_body[:MAX_RESPONSE_LENGTH - 3] + "..."
        response = f"[{self.state.cognitive.mode.upper()}] {response_body}"
        self._remember_episode(user_text, response, frame, act)
        self._trace("generate_response", f"output: {response[:80]}")
        self.reasoning_trace.append(f"Output: {response[:100]}")
        return response

    # ─── Имя собеседника и воспоминания ──────────────────────────
    _USER_NAME_SET = re.compile(r"^\s*(?:меня зовут|моё имя|мое имя|я\s+—|зови меня)\s+([A-Za-zА-Яа-яЁё\-]+)", re.IGNORECASE)
    _USER_NAME_ASK = re.compile(r"(как меня зовут|ты помнишь,? как меня зовут|кто я\??$|моё имя\?|мое имя\?)", re.IGNORECASE)

    def _handle_user_name(self, user_text: str) -> Optional[str]:
        m = self._USER_NAME_SET.match(user_text)
        if m and not user_text.strip().endswith("?"):
            name = m.group(1).strip().capitalize()
            # Не записываем имя только в legacy-ключ: Persons — единственный источник истины о текущем собеседнике и его…
            if getattr(self, "persons", None):
                result = self.persons.introduce(name)
                if not result.get("new"):
                    return f"[DUL] А, {name}! Узнала тебя."
            else:
                self.db.execute(
                    "INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('user_name', ?)", (name,)
                )
            return f"[DUL] Приятно познакомиться, {name}!"
        if self._USER_NAME_ASK.search(user_text.lower()):
            name = self.persons.name_of(self.persons.current) if getattr(self, "persons", None) else None
            if not name:
                row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='user_name'")
                name = row[0] if row and row[0] else None
            if name:
                return f"[DUL] Тебя зовут {name}."
            return "[DUL] Ты ещё не говорил мне своё имя. Скажи: «Меня зовут …»"
        return None

    def _recall_episodes(self, user_text: str, limit: int = 3) -> Optional[str]:
        """Ищет в эпизодической памяти прошлые реплики пользователя по теме."""
        words = [w for w in re.findall(r"[а-яёa-z0-9]+", user_text.lower())
                 if len(w) >= 3 and w not in STOP_WORDS]
        if not words:
            return None
        seen, lines = set(), []
        for w in words:
            for ep in self.episodic.search(stem(w) or w, limit=limit + 3):
                txt = (ep.get("user_text") or "").strip()
                if not txt or txt.lower() == user_text.lower().strip() or txt in seen or txt.endswith("?"):
                    continue
                seen.add(txt)
                lines.append(f"«{txt}»")
                if len(lines) >= limit:
                    break
        if not lines:
            return None
        return "Я помню, ты говорил: " + "; ".join(lines) + "."

    # ─── Фреймы и память ──────────────────────────────────────────
    def _extract_and_link_frame(self, user_text: str, act: str = "") -> Optional[dict]:
        try:
            frame = self.conceptual.extract_event_frame(user_text)
        except Exception as e:
            self.logger.debug(f"ConceptualCore: не извлечён frame ({e})")
            return None
        if not frame or not frame.get("action"):
            return frame
        # Вопросы и мнения остаются частью эпизода, но не должны автоматически становиться наблюдениями о мире/личном опыте.
        if act in ("QUESTION", "REFLECTION") or user_text.strip().endswith("?"):
            return frame
        actor = (frame.get("actor") or "user").strip()
        target = (frame.get("object") or frame.get("action")).strip()
        # Содержание сообщения не даёт права выдумывать время самого события.
        clock = getattr(self, "time_sense", None)
        if clock is not None:
            try:
                clock.record_occurrence(
                    subject=actor or "user",
                    action=frame.get("action") or "",
                    object=target or "",
                    occurred_at=None,
                    time_precision="unknown",
                    source="user_statement",
                    confidence=USER_TEACH_CONFIDENCE,
                    status="reported",
                    source_text=user_text[:1000],
                    event_id=(f"{self._current_turn_id}:reported_occurrence" if getattr(self, "_current_turn_id", None) else None),
                )
            except Exception as e:
                self.logger.debug(f"Временное событие не сохранено: {e}")
        if actor and target and actor != target:
            try:
                self.causal.add_edge(
                    actor, target, relation="personal_experience", confidence=0.3,
                    evidence_id=getattr(self, "_current_turn_id", None),
                )
            except Exception as e:
                self.logger.debug(f"CausalGraph: не записано personal_experience ({e})")
        if actor and target:
            self.hypothesis_engine.add_observation(
                concept_a=actor, concept_b=target,
                relation_type="personal_experience", context=user_text[:200],
                evidence_id=getattr(self, "_current_turn_id", None),
            )
        return frame

    def _remember_episode(self, user_text: str, response: str, frame: Optional[dict], act: str) -> None:
        if getattr(self, "_defer_episode_recording", False):
            if frame and frame.get("action") and act != "REFLECTION":
                self._deferred_episode_frames.append((frame, act))
            return
        importance = self._episode_importance(frame, act)
        episode_id = self.memory.remember_episode(
            user_text, response, importance=importance,
            turn_id=getattr(self, "_current_turn_id", None),
        )
        # Mind.finish обогатит эту же запись итогом принятого решения.
        self._last_episode_id = episode_id
        # Каждый завершённый диалоговый ход становится отдельным временным происшествием.
        clock = getattr(self, "time_sense", None)
        if clock is not None:
            try:
                occurred_at = clock.now().get("utc")
                clock.record_occurrence(
                    subject="echo",
                    action="dialogue_turn",
                    object=act or "UNKNOWN",
                    occurred_at=occurred_at,
                    time_precision="moment",
                    source="internal_dialogue",
                    confidence=1.0,
                    status="observed",
                    source_text=f"episode:{episode_id}",
                    event_id=(f"{episode_id}:echo" if episode_id else None),
                )
                # Отдельно отмечаем сам факт общения со стороны собеседника.
                clock.record_occurrence(
                    subject="user",
                    action="dialogue_turn",
                    object=act or "UNKNOWN",
                    occurred_at=occurred_at,
                    time_precision="moment",
                    source="dialogue_interaction",
                    confidence=1.0,
                    status="observed",
                    source_text=f"episode:{episode_id}",
                    event_id=(f"{episode_id}:user" if episode_id else None),
                )
            except Exception as e:
                self.logger.debug(f"Временная запись диалога не добавлена ({e})")
        # Автобиографический индекс хранит ссылку на эпизод, а не копию диалога.
        self_model = getattr(self, "self_model", None)
        if self_model is not None:
            try:
                self_model.record_experience(
                    description=f"Диалоговый эпизод: {act or 'UNKNOWN'}",
                    episode_id=episode_id,
                    source="dialogue_episode",
                    confidence=1.0,
                )
                self_model.record_self_state_observation(
                    source="dialogue_episode", episode_id=episode_id
                )
            except Exception as e:
                self.logger.debug(f"Автобиографический индекс не обновлён ({e})")
        # Сохраняем сам эпизод независимо от речевого акта.
        if frame and frame.get("action") and act != "REFLECTION":
            try:
                self._trigger_induction(frame)
            except Exception as e:
                self.logger.debug(f"Индукция не запущена ({e})")
        # Части резервного ответа уже сохранили собственные события и доказательства,
        # но один входящий ход остаётся одним полным эпизодом.
        deferred_frames = getattr(self, "_deferred_episode_frames", None) or []
        self._deferred_episode_frames = []
        for deferred_frame, deferred_act in deferred_frames:
            if deferred_frame and deferred_frame.get("action") and deferred_act != "REFLECTION":
                try:
                    self._trigger_induction(deferred_frame)
                except Exception as e:
                    self.logger.debug(f"Индукция фрагмента не запущена ({e})")

    def _episode_importance(self, frame: Optional[dict], act: str) -> float:
        base = 0.4
        if act in ("TEACHING", "CORRECTION"):
            base = 0.9
        elif act == "QUESTION":
            base = 0.6
        elif frame and frame.get("importance"):
            try:
                base = max(base, float(frame["importance"]))
            except (TypeError, ValueError):
                pass
        return max(0.0, min(base, 1.0))

    def _is_valid_fact(self, subject: str, obj: str) -> bool:
        if not subject or not obj:
            return False
        subj_stem = stem(normalize(subject))
        obj_stem = stem(normalize(obj))
        return subj_stem != obj_stem

    def _same_lemma(self, word1: str, word2: str) -> bool:
        """Проверяет, являются ли два слова формами одной лексемы."""
        if normalize(word1) == normalize(word2):
            return True
        try:
            morph = _get_morph()
            lemma1 = morph.parse(word1)[0].normal_form
            lemma2 = morph.parse(word2)[0].normal_form
            return normalize(lemma1) == normalize(lemma2)
        except Exception:
            return False

    def _add_to_graph(self, result: dict) -> None:
        """Сохраняет отдельный факт в граф через мост."""
        subject = result.get("subject", "")
        obj = result.get("object", "")
        relation = result.get("relation", "")
        confidence = result.get("confidence", 0.6)
        if subject and obj and relation:
            self.knowledge_extractor._add_to_graph(result)

    def _handle_feedback(self, user_text: str) -> Optional[str]:
        if not self._last_statement:
            return None
        text_lower = user_text.lower().strip().rstrip(".!,;:")
        if text_lower in FEEDBACK_POSITIVE:
            feedback = "верно"
        elif text_lower in FEEDBACK_NEGATIVE:
            feedback = "неверно"
        elif text_lower in FEEDBACK_QUALIFIED:
            feedback = text_lower
        else:
            return None
        statement = self._last_statement
        source, target, relation = statement.get("source", ""), statement.get("target", ""), statement.get("relation", "")
        if not source or not target or not relation:
            self._last_statement = None
            return None
        result = self.knowledge_revision.revise(source, target, relation, feedback, user_text)
        self._last_statement = None
        if result:
            status = result.get("status", "")
            new_conf = result.get("confidence", 0.5)
            if status == "confirmed":
                from_ai = self.db.fetchone(
                    "SELECT 1 FROM learning_journal WHERE subject=? AND relation=? AND object=? "
                    "AND method='ai_teacher' AND status='active'", (normalize(source), relation, normalize(target)))
                if from_ai:  # человек подтвердил слова ИИ-учителя — факт становится проверенным
                    self.db.execute(
                        "UPDATE learning_journal SET status='confirmed', updated=? WHERE subject=? AND relation=? "
                        "AND object=? AND method='ai_teacher' AND status='active'",
                        (time.time(), normalize(source), relation, normalize(target)))
                    self._learn_fact(source, relation, target, method="confirmed_ai")

                # Максимальное доверие — только после подтверждения Сёмой.
                current_name = self.persons.name_of(self.persons.current) if getattr(self, "persons", None) else None
                is_sema = normalize(current_name or "") in {"сёма", "сема"}
                if is_sema:
                    self.db.execute(
                        "UPDATE causal_edges SET confidence=1.0 WHERE source_concept=? "
                        "AND target_concept=? AND relation_type=?",
                        (normalize(source), normalize(target), relation))
                    self.db.execute(
                        "UPDATE graph_edges SET confidence_score=1.0, status='active' "
                        "WHERE source_node_id=? AND target_node_id=? AND UPPER(relation_type)=UPPER(?)",
                        (normalize(source), normalize(target), relation))
                    return "[DUL] Спасибо! Ты подтвердила этот факт. Теперь моя уверенность — 1.0."
                if from_ai:
                    return "[DUL] Спасибо! Я сохранила источник и отметила, что факт подтвердил собеседник."
                return f"[DUL] Отлично, я пометила этот факт как верный (уверенность: {new_conf:.1f})."
            elif status == "rejected":
                self.awareness.mark(normalize(source), relation, normalize(target), "rejected")
                return f"[DUL] Поняла, я понизила уверенность этого факта до {new_conf:.1f}. Расскажешь, как правильно?"
            elif status == "exception":
                return f"[DUL] Поняла, у этого факта есть исключения. Я понизила уверенность до {new_conf:.1f}."
            elif status == "outdated":
                return f"[DUL] Поняла, этот факт устарел. Я пометила его."
            elif status == "uncertain":
                return f"[DUL] Хорошо, я пометила этот факт как сомнительный."
        return None

    def _capture_object_teaching(self, concept: str, explanation: str) -> bool:
        if not concept or not explanation or not explanation.strip():
            return False
        concept_lower = concept.strip().lower()
        if concept_lower in STOP_WORDS:
            self.logger.info(f"Служебное слово '{concept_lower}' не сохранено в граф.")
            return True
        definition = explanation.strip().rstrip(".!,;:")[:500]
        fact = self._learn_fact(concept_lower, "HAS_DEFINITION", definition, method="object_teaching")
        self.logger.info(f"OBJECT-teaching: '{concept_lower}' = '{definition[:60]}...', сохранено={bool(fact)}")
        return bool(fact)

    def _trigger_induction(self, frame: dict) -> None:
        action = (frame.get("action") or "").strip()
        if not action:
            return
        rows = self.db.fetchall(
            "SELECT DISTINCT source_concept FROM causal_edges "
            "WHERE target_concept = ? AND relation_type = 'personal_experience' LIMIT 20",
            (normalize(action),)
        )
        if len(rows) < self.induction_threshold:
            return
        observations = [
            {"source": r[0], "target": action, "relation": "personal_experience", "confidence": 0.3, "id": None}
            for r in rows
        ]
        conclusion = self.inference.induce(observations)
        if conclusion:
            status = self.belief_manager.receive(conclusion)
            self.logger.info(
                f"Индукция по действию '{action}' (N={len(observations)}): "
                f"{conclusion.get('source')} -> {conclusion.get('target')}, статус={status}"
            )

    def _is_known_word(self, word: str) -> bool:
        """Слово известно, если оно есть в языковом ядре или участвует в сохранённом знании.
        Само по себе случайное наличие записи в graph_nodes больше не считается достаточным."""
        clean = (word or "").strip(".,!?():;\"'-").lower()
        if not clean:
            return False
        lemma = self._lemmatize_word(clean)
        forms = {normalize(clean), normalize(lemma), normalize(stem(clean)), normalize(stem(lemma))}
        forms.discard("")
        if any(self.causal.is_axiom(form) for form in forms):
            return True

        # Языковое ядро содержит не только символы/действия/состояния, но и свойства, наречия, логические и служебные…
        kernel = getattr(self, "_language_lexicon_cache", None)
        if kernel is None:
            kernel = set()
            rows = self.db.fetchall(
                "SELECT payload FROM graph_nodes WHERE provenance_source = 'tabula_rasa_language'"
            )
            for (payload,) in rows:
                try:
                    if isinstance(payload, bytes):
                        payload = payload.decode("utf-8")
                    data = json.loads(payload) if isinstance(payload, str) else (payload or {})
                    value = str(data.get("value", "")).strip().lower()
                    if value:
                        value_lemma = self._lemmatize_word(value)
                        kernel.update({
                            normalize(value), normalize(value_lemma),
                            normalize(stem(value)), normalize(stem(value_lemma)),
                        })
                except Exception:
                    continue
            self._language_lexicon_cache = kernel
        if forms & kernel:
            return True

        for form in forms:
            # learning_journal — долговременный журнал фактов и словарных связей.
            if self.db.fetchone(
                "SELECT 1 FROM learning_journal WHERE status = 'active' "
                "AND (LOWER(subject) = ? OR LOWER(object) = ?) LIMIT 1",
                (form, form),
            ):
                return True
            if self.db.fetchone(
                "SELECT 1 FROM causal_edges WHERE LOWER(source_concept) = ? OR LOWER(target_concept) = ? LIMIT 1",
                (form, form),
            ):
                return True
            if self.db.fetchone(
                "SELECT 1 FROM graph_edges WHERE LOWER(source_node_id) = ? OR LOWER(target_node_id) = ? LIMIT 1",
                (form, form),
            ):
                return True
        # Изолированный узел graph_nodes не доказывает, что слово изучено: он мог появиться как техническая/промежуточная…
        return False

    def _find_unknown_word(self, user_text: str) -> Optional[str]:
        if not user_text or not user_text.strip():
            return None
        if self.is_greeting(user_text):
            return None
        try:
            act = self.episode_builder.speech_act.classify(user_text)
            if act in ("GREETING", "CONFIRMATION", "DENIAL"):
                return None
        except Exception:
            pass
        # Не превращаем короткий социальный вопрос «как дела?» в урок лексики.
        understanding = getattr(self, "understanding", None)
        if understanding is not None:
            try:
                if understanding.means(user_text.strip().rstrip("?.!,;: ").lower()) == "вопрос о делах":
                    return None
            except Exception:
                pass
        # «Что нового?» — светский вопрос, а не повод спрашивать значение слова «новый».
        if re.match(r"^\s*(?:а\s+)?что\s+(?:у\s+тебя\s+)?нового\b", user_text.strip().lower()):
            return None
        # «Что тебя интересует?», «Какой вопрос тебя интересует?» — светские вопросы
        # о самой Эхо, а не повод спрашивать значение слова «интересовать»/«вопрос».
        if understanding is not None and understanding.curious_question(user_text):
            return None
        # Не просим объяснить отдельное слово, когда уже поняли обычный вопрос
        # или просьбу. Для прямого вопроса о значении слова этот путь остаётся.
        try:
            frame = understanding.sem.parser.parse(user_text) if understanding is not None else None
            direct_word_question = bool(re.search(
                r"\b(?:что\s+(?:такое|значит|означает)|кто\s+такой)\b",
                user_text.lower(),
            ))
            if frame is not None and frame.act == "command":
                return None
            if frame is not None and frame.act == "question" and not direct_word_question:
                return None
        except Exception:
            pass
        skill_name, _ = self.skills.parse_command(user_text)
        if skill_name:
            return None
        names = {
            str(getattr(understanding, "self_name", "") or "").lower(),
            str(getattr(understanding, "display_name", "") or "").lower(),
            str(getattr(understanding, "user_name", "") or "").lower(),
        }
        words = re.findall(r"[А-Яа-яЁёA-Za-z-]+", user_text)
        # A guessed or freshly confirmed speaker name is a dialogue reference,
        # not an unknown vocabulary item to append to the response.
        persons = getattr(self, "persons", None)
        if persons is None and understanding is not None:
            persons = getattr(understanding, "persons", None)
        content_words = self.pos_tagger.get_content_words(words)
        for word in content_words:
            clean = word.strip(".,!?():;\"'-").lower()
            if clean in names:
                continue
            try:
                if persons is not None and persons.find(clean):
                    continue
            except Exception:
                pass
            lemma = self._lemmatize_word(clean)
            key = normalize(lemma)
            if len(key) < 3 or clean in STOP_WORDS or key in STOP_WORDS:
                continue
            if not self._is_known_word(clean):
                return lemma
        return None

    def _build_answer_from_facts(self, concept: str) -> Optional[str]:
        try:
            result = self.memory.query(concept, query_type="fact")
            if not result:
                return None
            facts = result.get("facts", [])
            property_parts, definition_parts, action_parts, related_parts = [], [], [], []
            negative_parts = []
            from_ai_teacher = False
            # RELATED_TO означает ассоциацию, а не принадлежность к классу.
            # Определения формируются только из IS_A / HAS_DEFINITION.
            def add_unique(bucket, value: str) -> None:
                value = (value or "").strip()
                if value and value not in bucket:
                    bucket.append(value)

            for fact in facts:
                if not isinstance(fact, dict):
                    continue
                # memory.query возвращает ключи: source, target, relation, confidence, provenance
                fact_source = fact.get("source", "")
                fact_relation = (fact.get("relation", "") or "").upper()
                fact_target = fact.get("target", "")
                fact_confidence = float(fact.get("confidence", 0.5))
                fact_provenance = fact.get("provenance", "")
                if not fact_source or not fact_relation:
                    continue
                # Точное совпадение или лемматическое
                if fact_relation.startswith("NOT_"):
                    if normalize(fact_source) == normalize(concept) and fact_confidence >= 0.85:
                        add_unique(negative_parts, self._fact_to_text(
                            {"source": concept, "relation": fact_relation, "target": fact_target}))
                    continue
                if self._same_lemma(fact_source, fact_target) or normalize(fact_source) == normalize(fact_target):
                    continue  # «млекопитающее — это млекопитающее»
                if normalize(fact_source) == normalize(concept) or self._same_lemma(fact_source, concept):
                    # Фильтр по уверенности: показываем только факты с высоким confidence, если они не из external_db…
                    is_external = "external_db" in str(fact_provenance)
                    is_user = "user_teaching" in str(fact_provenance)
                    is_ai = "local_llm_teacher" in str(fact_provenance)
                    if is_ai and fact_confidence >= 0.3:
                        from_ai_teacher = True
                        is_external = True  # показываем, но с пометкой источника
                    if fact_relation in ("PERSONAL_EXPERIENCE", "HAS_NAME"):
                        continue
                    if not (is_external or is_user) and fact_confidence < 0.85:
                        continue
                    if fact_relation == "ENABLES":
                        fact_relation = "CAN_DO"
                    if fact_relation == "IS_A":
                        add_unique(definition_parts, f"{concept} — это {fact_target}")
                    elif fact_relation == "HAS_DEFINITION":
                        add_unique(definition_parts, f"{concept} — это {fact_target}")
                    elif fact_relation == "HAS_PROPERTY":
                        add_unique(property_parts, fact_target)
                    elif fact_relation == "CAN_DO":
                        add_unique(action_parts, f"{concept} может {fact_target}")
                    elif fact_relation == "LOCATED_IN":
                        add_unique(action_parts, f"{concept} находится в {fact_target}")
                    elif fact_relation == "RELATED_TO":
                        add_unique(related_parts, fact_target)
                    elif fact_relation in ("HAS_DEFINITION", "PART_OF", "MADE_OF", "USED_FOR"):
                        add_unique(property_parts, fact_target)
                    # LIKES, HAS, CAUSES, HELPS, MEANS… — не «признаки»; о них отвечает понимание
                elif normalize(fact_target) == normalize(concept) and fact_relation == "RELATED_TO":
                    # Обратные ConceptNet-связи часто являются словоформами или близкими ассоциациями.
                    if len(related_parts) < 3 and not self._same_lemma(fact_source, concept):
                        add_unique(related_parts, fact_source)
            parts = []
            if definition_parts:
                parts.extend(definition_parts[:4])
            if property_parts:
                parts.append(f"{concept} имеет признаки: {', '.join(property_parts[:6])}")
            if action_parts:
                parts.extend(action_parts[:4])
            if related_parts and not definition_parts:
                parts.append(f"{concept} связано с: {', '.join(related_parts[:5])}")
            if negative_parts:
                parts.extend(negative_parts[:4])
            if parts:
                tail = " Часть этого я знаю со слов ИИ-учителя." if from_ai_teacher else ""
                return "Я знаю, что " + "; ".join(parts) + "." + tail
            return None
        except Exception as e:
            self.logger.error(f"Ошибка в _build_answer_from_facts: {e}")
            return None

    def _semantic_search(self, user_text: str):
        rows = self.db.fetchall(
            "SELECT id, context, core_essence, actionable_wisdom, confidence_score "
            "FROM survival_matrix WHERE confidence_score > 0.1"
        )
        best_sim, best_law = 0.0, None
        for law_id, context, core_essence, wisdom, conf in rows:
            sim = self.embedder.similarity(user_text, context)
            if sim > best_sim and sim > 0.90:
                if len(context) < 30:
                    continue
                best_sim = sim
                best_law = {
                    "id": law_id, "context": context,
                    "core_essence": core_essence, "actionable_wisdom": wisdom,
                    "confidence_score": conf, "similarity": sim,
                }
        if best_law:
            return {"type": "law", "data": best_law}
        return None

    def _try_inference(self, user_text: str) -> Optional[str]:
        logic_markers = ["почему", "зачем", "что будет если", "если", "то", "все ли", "каждый ли", "следует ли"]
        if not any(m in user_text.lower() for m in logic_markers):
            return None

        content_words = self.pos_tagger.get_content_words(user_text.split())
        if len(content_words) < 2:
            return None

        # Собираем факты по всем содержательным понятиям вопроса, а не только
        # по первым двум словам. Один и тот же факт может попасть из нескольких
        # поисков — удаляем дубликаты до передачи в механизм вывода.
        unique_facts = {}
        for word in content_words:
            concept = word.strip(".,!?():;\"'-")
            if not concept:
                continue
            for fact in self.causal.find_facts_about(concept, min_confidence=0.5) or []:
                source = str(fact.get("source") or "").strip()
                target = str(fact.get("target") or "").strip()
                relation = str(fact.get("relation") or "").strip().upper()
                if not source or not target or not relation:
                    continue
                key = (source.casefold(), relation, target.casefold())
                previous = unique_facts.get(key)
                if previous is None or float(fact.get("confidence") or 0.0) > float(previous.get("confidence") or 0.0):
                    unique_facts[key] = fact

        if len(unique_facts) < 2:
            return None

        observations = [
            {
                "source": fact["source"],
                "target": fact["target"],
                "relation": fact["relation"],
                "confidence": fact.get("confidence", 0.0),
                "id": None,
            }
            for fact in unique_facts.values()
        ]
        conclusion = self.inference.induce(observations)
        if not conclusion:
            return None

        source = conclusion.get("source", "")
        target = conclusion.get("target", "")
        relation = conclusion.get("relation", "")
        return (
            f"[DUL] По имеющимся наблюдениям я предполагаю, что часть объектов "
            f"класса «{source}» связана отношением «{relation}» с «{target}». "
            "Это пока гипотеза, а не установленное правило."
        )

    def _try_concept_formation(self) -> Optional[str]:
        hypotheses = self.concept_formation.analyze()
        if hypotheses:
            for h in hypotheses[:1]:
                applied = self.concept_formation.apply(h)
                if applied:
                    name = h.get("suggested_concept", "")
                    members = h.get("members", [])
                    return f"[DUL] Я заметила общие свойства у {', '.join(members[:3])} и создала новый концепт: {name}."
        return None

    # ─── Очистка фактов ─────────────────────────────────────────
    def purge_llm_facts_gui(self) -> int:
        """
        Удаляет все факты, полученные от локальной LLM и кристаллизации.
        Возвращает количество удалённых рёбер.
        """
        try:
            self.db.execute(
                "DELETE FROM graph_edges WHERE provenance LIKE '%local_llm_teacher%'"
            )
            self.db.execute(
                "DELETE FROM graph_edges WHERE provenance LIKE '%crystallization%'"
            )
            row = self.db.fetchone("SELECT changes()")
            count = row[0] if row else 0
            self.logger.info(f"[PURGE] Удалено {count} фактов от LLM и кристаллизации.")
            return count
        except Exception as e:
            self.logger.error(f"[PURGE] Ошибка очистки: {e}")
            return -1

    # ─── Личность ─────────────────────────────────────────────────
    def get_personality_weights(self) -> dict:
        return self.state.get_personality_weights()

    def apply_weight_delta(self, changes: dict):
        self.state.apply_weight_delta(changes)
        self.save_personality_state()

    def reset_personality_weights(self):
        self.state.reset_personality_weights()
        self.save_personality_state()

    def save_personality_state(self):
        try:
            state_json = self.state.to_json()
            self.db.execute(
                "INSERT OR REPLACE INTO reflection_log (timestamp, event_type, summary, details) "
                "VALUES (?, 'personality_snapshot', 'Веса личности', ?)",
                (datetime.now().isoformat(), state_json)
            )
        except Exception:
            pass

    def internal_monologue(self) -> str:
        edge_count = self.causal.edge_count() if hasattr(self.causal, 'edge_count') else len(getattr(self.causal, 'edges', []))
        last_steps = list(self.reasoning_trace)[-3:]
        steps_str = '\n'.join(f'  - {s}' for s in last_steps)
        return (
            f"Внутренний монолог:\n"
            f"Автономия: {self.autonomy_index:.2f}, Валентность: {self.state.personality.valence:.2f}\n"
            f"Граф имеет {edge_count} рёбер\n"
            f"Последние шаги:\n{steps_str}"
        )
