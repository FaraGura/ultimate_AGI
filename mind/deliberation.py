"""Внутренний диалог: Эхо проверяет свой первый ответ, прежде чем сказать его.

Первый ответ (как ответила бы сразу) разбирается на утверждения, а их —
на звенья: «страус — птица», «птица может летать». Дальше Эхо задаёт себе
вопросы, как задал бы их внимательный собеседник:
  — откуда я знаю каждое звено? (от человека, из внешней базы, от ИИ-учителя, вывела сама)
  — а нет ли исключений? (есть ли среди птиц те, кто не летает)
  — не противоречит ли это другому, что я знаю?
Каждый вопрос — мысль в журнале действия. Итог — уверенность и, если нужно,
поправка к ответу: оговорка про исключения, сомнение или встречный вопрос.
"""
import json
import re
import time
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize
from mind.actions import MECHANISMS

# Надёжность источника — не запрет на несогласие и не гарантия истинности.
# Сведения собеседника получают высокий исходный вес, но остаются
# проверяемыми и могут быть пересмотрены при появлении противоречащих данных.
TRUST = {
    "innate": (0.95, "это заложено в исходных знаниях"),
    "confirmed_ai": (0.95, "это было подтверждено человеком"),
    "statement": (0.85, "это сообщил собеседник; исходное доверие высокое, но не абсолютное"),
    "user": (0.85, "это сообщил собеседник; исходное доверие высокое, но не абсолютное"),
    "correction": (0.85, "это поправка собеседника; учитываю её как сильное свидетельство"),
    "external": (0.75, "это получено из внешней базы знаний"),
    "ai_teacher": (0.6, "это сообщил ИИ-учитель и пока нет независимого подтверждения"),
    "self_formed": (0.55, "это мой собственный вывод; проверяю его основания"),
    "induction": (0.55, "это моя гипотеза, а не установленный факт"),
}


class Deliberation:
    def __init__(self, core):
        self.core = core
        self.db = core.db

    @property
    def aw(self):
        return self.core.awareness

    # ─── Откуда я это знаю ──────────────────────────────────────
    def source(self, s: str, rel: str, o: str) -> Tuple[float, str]:
        key = self.aw._lemma_key(o)
        rows = self.db.fetchall("SELECT object, method FROM learning_journal WHERE subject=? AND relation=? "
                                "AND status IN ('active','confirmed')", (normalize(s), rel))
        for obj, method in rows:
            if self.aw._lemma_key(obj) == key:
                m = method or "statement"
                for k, v in TRUST.items():
                    if m.startswith(k):
                        return v
                return TRUST["statement"]
        for f in self.aw._out(s, rel):
            if self.aw._lemma_key(f.get("target", "")) == key:
                prov = str(f.get("provenance", ""))
                if "local_llm_teacher" in prov:
                    return TRUST["ai_teacher"]
                if "user_teaching" in prov:
                    return TRUST["statement"]
                return TRUST["external"]
        return TRUST["self_formed"]

    # ─── Звенья утверждения ─────────────────────────────────────
    @staticmethod
    def links(c: Dict) -> List[Tuple[str, str, str]]:
        path = c.get("path") or [c["s"]]
        out = [(path[i], "IS_A", path[i + 1]) for i in range(len(path) - 1)]
        if c["rel"] != "IS_A":
            holder = path[-1]
            out.append((holder, c["rel"] if c.get("verdict", True) else "NOT_" + c["rel"], c["o"]))
        return out

    def exceptions(self, c: Dict) -> List[str]:
        """Если ответ получен по правилу для категории — есть ли в категории исключения?"""
        path = c.get("path") or []
        if len(path) < 2 or c["rel"] == "IS_A":
            return []
        holder = path[-1]
        rel = c["rel"]
        opposite = rel if not c.get("verdict", True) else "NOT_" + rel
        members = [normalize(f["source"]) for f in self.aw._in(holder, "IS_A")]
        out = []
        for m in dict.fromkeys(members):
            if m in path or self.core._same_lemma(m, c["s"]):
                continue
            if self.aw._has(m, opposite, c["o"]):
                out.append(m)
        return out[:3]

    @staticmethod
    def _journal_safe(value, depth=0):
        """Сводит контекст решения к JSON-совместимым данным для ActionLog."""
        if depth > 6:
            return str(value)[:500]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {
                str(key): Deliberation._journal_safe(item, depth + 1)
                for key, item in list(value.items())[:100]
            }
        if isinstance(value, (list, tuple, set)):
            return [Deliberation._journal_safe(item, depth + 1) for item in list(value)[:100]]
        # Не сериализуем произвольные объекты и не даём им сорвать сохранение хода.
        return str(value)[:500]

    # ─── До ответа: выбор типа реакции ────────────────────────────
    def prepare_dialogue(self, user_text: str, frame=None) -> Dict:
        """До ответа сопоставляет речевой акт, смысл, контекст и доступное состояние."""
        u = getattr(self.core, "understanding", None)
        history = list(getattr(u, "history", []) or []) if u is not None else []
        thoughts = ["Шаг 1. Определяю речевое действие и содержание реплики, не приписывая человеку скрытую цель."]

        def frame_terms(value) -> set:
            if value is None:
                return set()
            terms = set()
            for ref in (getattr(value, "subj", None), getattr(value, "obj", None),
                        getattr(value, "nominal", None), getattr(value, "experiencer", None),
                        getattr(value, "wh_target", None)):
                if ref is not None and getattr(ref, "lemma", ""):
                    terms.add(normalize(ref.lemma))
                    terms.update(normalize(x) for x in (getattr(ref, "mods", []) or []) if x)
            for word in (getattr(value, "pred", ""), getattr(value, "xcomp", "")):
                if word:
                    terms.add(normalize(word))
            return {x for x in terms if x}

        current_terms = frame_terms(frame)
        act = getattr(frame, "act", None) if frame is not None else None
        pred = normalize(getattr(frame, "pred", "") or "")
        subj = getattr(getattr(frame, "subj", None), "kind", "")
        tense = getattr(frame, "tense", "") if frame is not None else ""
        has_personal_state = bool(frame is not None and (
            subj in ("speaker", "self") or getattr(frame, "experiencer", None) is not None
        ))

        hypothetical = getattr(frame, "mood", "indicative") == "conditional" if frame is not None else False
        if hypothetical:
            thoughts.append("В реплике есть условная/сослагательная форма: рассматриваю её как возможность, желание или предположение, а не как свершившийся факт.")
        if act == "question":
            scores = {"answer": 0.95, "clarify": 0.35, "acknowledge": 0.15, "advise": 0.05}
            evidence = "Есть прямой вопрос: приоритет — ответить по существу."
        elif act == "command":
            scores = {"fulfil": 0.9, "clarify": 0.55, "acknowledge": 0.1, "decline": 0.05}
            evidence = "Есть просьба: проверяю ясность, выполнимость и ограничения."
        elif frame is None:
            scores = {"neutral": 0.6, "clarify": 0.3, "ask": 0.2}
            evidence = "Смысловая рамка не построена; не выдаю догадку за понимание."
        else:
            # Открытый разговор — полноценный режим, а не отсутствие задачи.
            if has_personal_state:
                scores = {"acknowledge": 0.72, "continue": 0.62, "ask": 0.28,
                          "align": 0.18, "advise": 0.08}
                evidence = "Реплика касается состояния или позиции участника; сначала соразмерный отклик, не совет."
            elif pred:
                scores = {"acknowledge": 0.68, "continue": 0.58, "ask": 0.24,
                          "align": 0.12, "advise": 0.06}
                evidence = "Есть содержательное утверждение без поручения; можно развить мысль или кратко откликнуться."
            else:
                scores = {"acknowledge": 0.55, "continue": 0.45, "ask": 0.2, "neutral": 0.35}
                evidence = "Содержание распознано не полностью; сохраняю открытый, ненавязчивый ответ."

        # Тема может тянуться через несколько обменов, поэтому сравниваю
        # текущую мысль с несколькими недавними репликами обеих сторон.
        # Давность снижает вес; далёкая случайная общность не оживляет старую тему.
        context_matches = []
        if current_terms and u is not None:
            try:
                for distance, item in enumerate(reversed(history)):
                    if not isinstance(item, (tuple, list)) or len(item) < 2:
                        continue
                    role, utterance = item[0], item[1]
                    if role not in ("user", "echo") or not isinstance(utterance, str):
                        continue
                    previous_terms = {
                        normalize(u._lemma(word))
                        for word in re.findall(r"[А-Яа-яЁёA-Za-z-]+", utterance.lower())
                        if len(word) > 2
                    }
                    shared = current_terms & previous_terms
                    if not shared:
                        continue
                    raw_strength = len(shared) / max(1, len(current_terms))
                    recency = 0.82 ** distance
                    context_matches.append({
                        "role": role,
                        "distance": distance,
                        "strength": raw_strength * recency,
                        "shared": sorted(shared)[:8],
                    })
            except Exception:
                context_matches = []

        best_context = max(context_matches, key=lambda item: item["strength"], default=None)
        overlap = float(best_context["strength"]) if best_context else 0.0
        if best_context and overlap >= 0.20 and "continue" in scores:
            scores["continue"] += min(0.20, overlap * 0.22)
            evidence += (
                " Нашла смысловую связь с недавней частью разговора "
                f"({best_context['role']}, глубина {best_context['distance']}); "
                "учитываю её, не считая тему неизменной."
            )
        elif history and "continue" in scores:
            evidence += " Проверила несколько недавних реплик; надёжной связи с прежней темой не нашла."


        # Проверяю не только предыдущую реплику пользователя, но и собственную:
        # короткий ответ часто относится именно к вопросу или мысли Эхо.
        # Это связь между речевыми ходами, а не перенос фактов из одной реплики в другую.
        previous_echo_frame = None
        previous_echo_text = ""
        previous_echo_speech_act = {}
        if u is not None:
            previous_echo = next(
                (item[1] for item in reversed(history)
                 if isinstance(item, (tuple, list)) and len(item) > 1
                 and item[0] == "echo" and isinstance(item[1], str)),
                "",
            )
            if previous_echo:
                # Ответ Эхо хранится вместе с режимной меткой. Удаляю её до
                # разбора: иначе Parser может не увидеть вопрос в конце фразы.
                previous_echo_text = re.sub(
                    r"^\s*\[[^\]]{1,40}\]\s*", "", previous_echo
                ).strip()
                try:
                    previous_echo_frame = u.sem.parser.parse(previous_echo_text)
                    if previous_echo_frame is not None:
                        previous_act = getattr(previous_echo_frame, "act", None) or "statement"
                        previous_mood = getattr(previous_echo_frame, "mood", None) or "indicative"
                        previous_echo_speech_act = {
                            "speaker": "echo",
                            "act": previous_act,
                            "predicate": normalize(getattr(previous_echo_frame, "pred", "") or ""),
                            "subject": normalize(getattr(getattr(previous_echo_frame, "subj", None), "lemma", "") or ""),
                            "object": normalize(getattr(getattr(previous_echo_frame, "obj", None), "lemma", "") or ""),
                            "experiencer": normalize(getattr(getattr(previous_echo_frame, "experiencer", None), "lemma", "") or ""),
                            "mood": previous_mood,
                            "negated": bool(getattr(previous_echo_frame, "neg", False)),
                            "epistemic_status": (
                                "open_question" if previous_act == "question"
                                else "hypothetical_utterance" if previous_mood == "conditional"
                                else "uttered_unverified"
                            ),
                            "text": previous_echo_text[:500],
                        }
                except Exception:
                    previous_echo_frame = None
                    previous_echo_speech_act = {}

        dialogue_link = {"kind": "none", "confidence": 0.0, "evidence": []}
        if previous_echo_frame is not None and frame is not None:
            previous_echo_terms = frame_terms(previous_echo_frame)
            shared_echo_terms = current_terms & previous_echo_terms
            previous_was_question = getattr(previous_echo_frame, "act", None) == "question"
            current_is_response = act not in ("question", "command")
            question_participants = (
                getattr(previous_echo_frame, "subj", None),
                getattr(previous_echo_frame, "experiencer", None),
            )
            question_targets_user = any(
                getattr(ref, "kind", None) == "speaker"
                for ref in question_participants if ref is not None
            )
            personal_answer = has_personal_state and question_targets_user
            if previous_was_question and current_is_response and (
                personal_answer or shared_echo_terms
            ):
                personal_reply = bool(personal_answer or subj == "speaker")
                dialogue_link = {
                    "kind": "answer_to_echo_question",
                    "confidence": 0.88 if personal_reply else 0.72,
                    "evidence": [
                        "предыдущая реплика Эхо распознана как вопрос после снятия режимной метки",
                        "текущая реплика содержит личное состояние или общие смысловые опоры с вопросом",
                    ],
                }
                if "acknowledge" in scores:
                    scores["acknowledge"] += 0.10
                if "continue" in scores:
                    scores["continue"] += 0.06
                evidence += " Сопоставила текущую реплику с содержанием моего предыдущего вопроса; отвечаю в рамках этого обмена."
            elif shared_echo_terms:
                strength = min(1.0, len(shared_echo_terms) / max(1, len(current_terms)))
                dialogue_link = {
                    "kind": "continues_echo_topic",
                    "confidence": round(strength, 2),
                    "evidence": sorted(shared_echo_terms)[:6],
                }
                if strength >= 0.25 and "continue" in scores:
                    scores["continue"] += min(0.12, strength * 0.12)
                    evidence += " Нашла смысловые опоры в моей предыдущей реплике; вероятно, собеседник продолжает эту мысль."
            elif getattr(frame, "deictic", False):
                dialogue_link = {
                    "kind": "deictic_follow_up",
                    "confidence": 0.35,
                    "evidence": ["указательная конструкция без надёжно восстановленного предмета"],
                }
                if "clarify" in scores:
                    scores["clarify"] += 0.08
                evidence += " Указание может относиться к моей прошлой реплике, но предмет не восстановлен однозначно."

        # Энергия влияет на сложность выбранного ответа, но не отключает сам процесс размышления.
        affect = getattr(u, "affect", None) if u is not None else None
        energy = float(getattr(affect, "energy", 1.0)) if affect is not None else 1.0
        valence = float(getattr(affect, "valence", 0.0)) if affect is not None else 0.0

        # Время и личность — не отдельные декоративные модули: они входят
        # в контекст каждого решения. Сохраняем реальные часы и живое состояние,
        # не выводя из них вымышленные переживания или биографические факты.
        self_snapshot = {}
        model = getattr(self.core, "self_model", None)
        if model is not None:
            try:
                # Один согласованный снимок: живая ситуация, биография,
                # намерения и временная шкала относятся к одному моменту.
                self_snapshot = model.snapshot()
            except Exception:
                self_snapshot = {}
        time_context = {}
        clock = getattr(self.core, "time_sense", None)
        if clock is not None:
            try:
                temporal = self_snapshot.get("temporal") or clock.snapshot()
                time_context = {
                    "now": self._journal_safe(temporal.get("now", {})),
                    "continuity": self._journal_safe(
                        temporal.get("continuity_since_previous_run", {})
                    ),
                    "recent_events": self._journal_safe(
                        (temporal.get("recent_events") or [])[-3:]
                    ),
                    "recent_occurrences": self._journal_safe(
                        (temporal.get("recent_occurrences") or [])[-3:]
                    ),
                    "recent_observations": self._journal_safe(
                        (temporal.get("recent_observations") or [])[-3:]
                    ),
                }
            except Exception:
                time_context = {}
        sleep_workspace = {}
        if model is not None:
            try:
                # Кандидаты, полученные во сне, должны быть доступны следующему
                # циклу размышления. Это не готовые черты личности и не факты.
                sleep_workspace = model.sleep_reflection_snapshot()
            except Exception:
                sleep_workspace = {}
        self_context = {}
        if self_snapshot:
            try:
                # Учитываю автобиографический контекст, не превращая его в черты характера.
                live = self_snapshot.get("live", {}) or {}
                current_person = live.get("current_person") or {}
                person_node = current_person.get("node")
                relationship_notes = (self_snapshot.get("relationship_notes") or {}).get(
                    person_node, []
                ) if person_node else []
                patterns = self_snapshot.get("decision_patterns") or {}
                recent_patterns = sorted(
                    patterns.values(),
                    key=lambda item: float(item.get("last_seen_at") or 0.0),
                )[-6:]
                self_context = self._journal_safe({
                    "identity": self_snapshot.get("identity", {}),
                    "capabilities": self_snapshot.get("capabilities", {}),
                    "limitations": self_snapshot.get("limitations", {}),
                    "recent_experiences": (self_snapshot.get("autobiographical_index") or [])[-5:],
                    "active_intentions": [
                        item for item in (self_snapshot.get("intentions") or [])
                        if item.get("status") == "active"
                    ][-5:],
                    "active_goals": (live.get("active_goals") or [])[-5:],
                    "decision_patterns": recent_patterns,
                    "position_changes": (self_snapshot.get("position_changes") or [])[-8:],
                    "position_history": (self_snapshot.get("position_history") or [])[-12:],
                    "memory_safety": self_snapshot.get("memory_safety") or {},
                    "self_reflections": (self_snapshot.get("self_observations") or [])[-6:],
                    "sleep_reflections": {
                        key: list((sleep_workspace.get(key) or {}).values())[-5:]
                        for key in ("decisions", "temporal", "causal", "followups")
                    },
                    "current_person": current_person,
                    "relationship_notes": relationship_notes[-5:],
                    "live": live,
                })
            except Exception:
                self_context = {}
        mood = None
        if affect is not None:
            try:
                mood = self._journal_safe(affect.mood())
            except Exception:
                mood = None
        if "advise" in scores and not has_personal_state:
            scores["advise"] -= 0.04
        if energy < 0.3 and "acknowledge" in scores:
            scores["acknowledge"] += 0.04
            evidence += " Сил немного; выбираю более короткий ход, не пропуская анализ."
        if valence < -0.4 and "align" in scores:
            # Негативное настроение Эхо само по себе не доказывает согласие с собеседником.
            scores["align"] -= 0.08

        thoughts.append("Шаг 2. Разбираю смысловые признаки: " +
                        ", ".join(x for x in (f"акт={act or 'неизвестен'}",
                                             f"сказуемое={pred or 'не распознано'}",
                                             f"время={tense or 'не указано'}",
                                             f"связь с прошлой репликой={overlap:.2f}",
                                             f"связь с моей репликой={dialogue_link['kind']}") if x) + ".")
        if dialogue_link["kind"] != "none":
            thoughts.append(
                "Связь между ходами: " + dialogue_link["kind"] +
                "; уверенность " + f"{dialogue_link['confidence']:.2f}" +
                ". Основания: " + ", ".join(dialogue_link["evidence"]) + "."
            )
        thoughts.append("Шаг 3. Сопоставляю возможные типы реакции: " +
                        ", ".join(f"{name} ({score:.2f})" for name, score in scores.items()) + ".")
        attention_state = relevant_context.get("attention") or {}
        if attention_state.get("focus_concepts"):
            thoughts.append(
                "Фокус внимания связан с понятиями: " +
                ", ".join(attention_state["focus_concepts"][:6]) +
                f"; найдено опор в памяти: {len(attention_state.get('facts') or [])} фактов " +
                f"и {len(attention_state.get('episodes') or [])} эпизодов."
            )
        thoughts.append(f"Шаг 4. Учитываю рабочую историю ({len(history)} реплик), собственное состояние "
                        f"(энергия {energy:.2f}, валентность {valence:.2f}) и не превращаю их в скрытую цель человека.")
        if time_context.get("now"):
            now = time_context["now"]
            thoughts.append("Временной контекст: сейчас " + str(now.get("local", now.get("utc", "время неизвестно"))) +
                            "; длительность текущего запуска " +
                            f"{float(now.get('session_elapsed_seconds', 0.0)):.1f} с.")
            continuity = time_context.get("continuity") or {}
            if continuity.get("elapsed_seconds") is not None:
                thoughts.append("С момента предыдущего запуска прошло примерно " +
                                f"{float(continuity['elapsed_seconds']):.1f} с; это интервал между сессиями, "
                                "а не непрерывное наблюдение.")
        if time_context:
            temporal_count = sum(
                len(time_context.get(key) or [])
                for key in ("recent_events", "recent_occurrences", "recent_observations")
            )
            if temporal_count:
                thoughts.append(
                    f"Проверяю временную историю: доступны {temporal_count} недавних "
                    "событий, отдельных происшествий и наблюдений; различаю сообщение, "
                    "наблюдение и подтверждённое состояние."
                )
        if self_context:
            identity = self_context.get("identity") or {}
            experiences = self_context.get("recent_experiences") or []
            intentions = self_context.get("active_intentions") or []
            goals = self_context.get("active_goals") or []
            person = self_context.get("current_person") or {}
            relations = self_context.get("relationship_notes") or []
            thoughts.append(
                "Сверяю ответ с устойчивой моделью себя: "
                f"имя «{identity.get('name', 'не указано')}», "
                f"{len(experiences)} недавних автобиографических записей, "
                f"{len(intentions)} собственных активных намерений и {len(goals)} текущих целей, "
                f"{len(self_context.get('decision_patterns') or [])} накопленных поведенческих шаблонов, "
                f"{len(self_context.get('self_reflections') or [])} самонаблюдений. "
                "Это свидетельства для размышления, а не заранее заданные черты личности."
            )
            thoughts.append(
                "Автобиографическая память защищена: личные события не считаются ненужными "
                "и не подвергаются автоматическому угасанию или удалению."
            )
            if person:
                thoughts.append(
                    "Учитываю контекст собеседника: "
                    f"{person.get('name') or person.get('node') or 'личность не определена'}, "
                    f"записей об отношениях и взаимодействии — {len(relations)}. "
                    "Не вывожу личные качества человека из одной реплики."
                )
        # Контекст прошлого опыта влияет на выбор только при совпадении
        # предметного содержания текущей реплики. Само наличие цели или
        # воспоминания не превращает обычный разговор в продолжение задачи.
        def content_terms(value):
            if isinstance(value, dict):
                # Goal descriptions may contain a concrete concept among generic
                # words such as "изучить концепт"; discard those generic terms.
                fields = ("description", "interpretation", "action", "object",
                          "subject", "predicate", "value", "earlier_value",
                          "later_value", "concept", "label", "title", "summary",
                          "intent", "mechanism", "mode", "source", "target")
                value = " ".join(str(value.get(k, "")) for k in fields)
            elif isinstance(value, (list, tuple, set)):
                value = " ".join(str(item) for item in value)
            if not isinstance(value, str):
                return set()
            terms = set()
            for word in re.findall(r"[А-Яа-яЁёA-Za-z-]+", value.lower()):
                if len(word) < 3:
                    continue
                try:
                    lemma = normalize(u._lemma(word)) if u is not None else normalize(word)
                except Exception:
                    lemma = normalize(word)
                if lemma and lemma not in {
                    "это", "как", "что", "когда", "где", "для", "при", "про",
                    "быть", "мочь", "который", "мой", "твой", "наш", "ваш",
                    "сейчас", "тогда", "очень", "просто", "уже", "ещё", "еще",
                    "концепт", "связь", "связей", "изучить"
                }:
                    terms.add(lemma)
            return terms

        # Смысловые опоры берутся из разобранной рамки (участники и сказуемое).
        # Одного случайного совпадения в длинном тексте недостаточно: для
        # контекста нужна опора в текущем смысле либо несколько общих понятий.
        dialogue_terms = current_terms or content_terms(user_text)
        relevant_context = {
            "goals": [], "experiences": [], "temporal": [],
            "self_reflections": [], "temporal_reflections": [],
            "causal_reflections": [], "followups": [],
            "decision_reflections": [], "position_changes": [],
            "position_history": [], "decision_patterns": [],
            "memory_safety": {}, "attention": {}, "sleep_focus": [],
            "curiosity": None,
        }

        # Внимание участвует в каждом обычном ходе: использует не только
        # поверхность фразы, но и понятия, извлечённые из смысловой рамки.
        attention = getattr(self.core, "attention", None)
        if attention is not None:
            try:
                focused = attention.focus(user_text, context=sorted(dialogue_terms))
                focused_facts = []
                for fact in (focused.get("facts") or [])[:8]:
                    if not isinstance(fact, dict):
                        continue
                    fact_terms = content_terms(fact)
                    matched = dialogue_terms & fact_terms
                    anchors = current_terms & matched
                    if not anchors and len(matched) < 2:
                        continue
                    strength = min(
                        1.0,
                        0.55 * len(anchors) + 0.35 * len(matched - anchors),
                    )
                    try:
                        confidence = float(fact.get("confidence", 0.5))
                    except (TypeError, ValueError):
                        confidence = 0.5
                    confidence = max(0.0, min(1.0, confidence))
                    enriched = dict(fact)
                    enriched.update({
                        "matched_terms": sorted(matched)[:8],
                        "relevance": round(
                            strength * (0.5 + 0.5 * confidence), 3
                        ),
                        "status": "retrieved_evidence",
                    })
                    focused_facts.append(enriched)
                relevant_context["attention"] = {
                    "focus_concepts": list(focused.get("focus_concepts") or [])[:12],
                    "facts": focused_facts,
                    "episodes": list(focused.get("episodes") or [])[:3],
                }
                curiosity = getattr(self.core, "curiosity_engine", None)
                if curiosity is not None:
                    candidate = curiosity.discover_dialogue_interest(
                        focused_facts, dialogue_terms
                    )
                    if candidate:
                        relevant_context["curiosity"] = candidate
            except Exception:
                relevant_context["attention"] = {"unavailable": True}

        # Вопросы, оставленные предыдущей фазой сна, возвращаются в дневное
        # внимание только при содержательном совпадении с текущей репликой.
        shadow = getattr(self.core, "shadow_learning", None)
        if shadow is not None and dialogue_terms:
            try:
                for focus in shadow.prioritized_sleep_focus(limit=40, status="open"):
                    if not isinstance(focus, dict) or int(focus.get("evidence_count", 0)) < 2:
                        continue
                    evidence = focus.get("evidence") or []
                    evidence_objects = " ".join(
                        str(item.get("object") or "")
                        for item in evidence if isinstance(item, dict)
                    )
                    evidence_sources = " ".join(
                        str(item.get("source_text") or "")
                        for item in evidence if isinstance(item, dict)
                    )
                    focus_terms = content_terms({
                        "subject": focus.get("subject", ""),
                        "relation": focus.get("relation", ""),
                        "target": evidence_objects,
                        "summary": evidence_sources,
                    })
                    matched = dialogue_terms & focus_terms
                    anchors = current_terms & matched
                    if not anchors and len(matched) < 2:
                        continue
                    strength = min(
                        1.0,
                        0.55 * len(anchors) + 0.25 * len(matched - anchors),
                    )
                    enriched = dict(focus)
                    enriched.update({
                        "matched_terms": sorted(matched)[:8],
                        "relevance": round(min(1.0, strength), 3),
                        "status": "open_sleep_question",
                    })
                    relevant_context["sleep_focus"].append(enriched)
                relevant_context["sleep_focus"].sort(
                    key=lambda item: (
                        item["relevance"] * (0.65 + 0.35 * float(item.get("priority", 0.0))),
                        item.get("priority", 0.0),
                        item.get("evidence_count", 0),
                    ),
                    reverse=True,
                )
                relevant_context["sleep_focus"] = relevant_context["sleep_focus"][:4]
                for focus in relevant_context["sleep_focus"]:
                    try:
                        shadow.record_sleep_focus_review(
                            focus.get("focus_key"), "needs_more_evidence"
                        )
                    except Exception:
                        pass
            except Exception:
                relevant_context["sleep_focus"] = []

        def relevance(record, require_subject=False):
            record_terms = content_terms(record)
            matched = dialogue_terms & record_terms
            anchors = current_terms & matched
            subject_terms = content_terms(record.get("subject", "")) if isinstance(record, dict) else set()
            subject_match = bool(current_terms & subject_terms)
            if require_subject and not subject_match and len(anchors) < 2:
                return None
            if not require_subject and not anchors and len(matched) < 2:
                return None
            # A subject/predicate match is stronger than incidental overlap.
            strength = min(1.0, 0.55 * len(anchors) + 0.35 * len(matched - anchors))
            if subject_match:
                strength = min(1.0, strength + 0.25)
            return {"matched": sorted(matched)[:5], "strength": round(strength, 2),
                    "subject_match": subject_match}

        for goal in (self_context.get("active_goals") or []):
            match = relevance(goal)
            if match:
                relevant_context["goals"].append({
                    "description": goal.get("description", ""),
                    "matched_terms": match["matched"],
                    "relevance": match["strength"],
                })
        for experience in (self_context.get("recent_experiences") or []):
            match = relevance(experience)
            if match:
                relevant_context["experiences"].append({
                    "description": experience.get("description", ""),
                    "matched_terms": match["matched"],
                    "relevance": match["strength"],
                })
        for record_type in ("recent_occurrences", "recent_observations", "recent_events"):
            for record in (time_context.get(record_type) or []):
                # Для временной записи важен тот же объект/участник или
                # несколько совпавших смысловых опор; общий глагол не связывает события.
                match = relevance(record, require_subject=True)
                if match:
                    temporal_item = {
                        "kind": record_type,
                        "matched_terms": match["matched"],
                        "relevance": match["strength"],
                        "status": record.get("status"),
                        "source": record.get("source"),
                        "event_time": record.get("occurred_at"),
                        "time_precision": record.get("time_precision"),
                    }
                    # Вычисляю длительность только от времени самого события.
                    # recorded_at — время получения сведений, а не время события.
                    event_time = record.get("occurred_at")
                    if event_time and clock is not None:
                        try:
                            elapsed = clock.elapsed_since(event_time)
                            if elapsed is not None and elapsed >= 0:
                                temporal_item["elapsed_since_event_seconds"] = round(elapsed, 1)
                            elif elapsed is not None:
                                temporal_item["clock_relation"] = "event_timestamp_in_future_or_clock_changed"
                        except Exception:
                            pass
                    relevant_context["temporal"].append(temporal_item)

        # Самонаблюдения и выводы сна возвращаются в следующий цикл мышления.
        # Кандидаты учитываются только при предметном совпадении и сохраняют
        # свой статус: повторение мысли не превращает её в черту характера.
        for record in (self_context.get("self_reflections") or []):
            match = relevance(record)
            if match:
                relevant_context["self_reflections"].append({
                    "description": record.get("description", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.5, 2),
                    "status": record.get("status", "candidate"),
                })
        for record in (self_context.get("sleep_reflections", {}).get("temporal") or []):
            match = relevance(record, require_subject=True)
            if match:
                relevant_context["temporal_reflections"].append({
                    "subject": record.get("subject", ""),
                    "predicate": record.get("predicate", ""),
                    "interpretation": record.get("interpretation", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.6, 2),
                    "status": record.get("status", "candidate"),
                })
        sleep_reflections = self_context.get("sleep_reflections") or {}
        for record in (sleep_reflections.get("causal") or []):
            match = relevance(record)
            if match:
                relevant_context["causal_reflections"].append({
                    "source": record.get("source", ""),
                    "target": record.get("target", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.45, 2),
                    "status": record.get("status", "candidate"),
                    "confidence": record.get("confidence"),
                    "alternatives_checked": bool(record.get("alternatives_checked", False)),
                })
        for record in (sleep_reflections.get("followups") or []):
            match = relevance(record)
            if match:
                relevant_context["followups"].append({
                    "description": record.get("description", record.get("kind", "")),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.7, 2),
                    "status": record.get("status", "pending_review"),
                })
        for record in (sleep_reflections.get("decisions") or []):
            match = relevance(record)
            if match:
                relevant_context["decision_reflections"].append({
                    "interpretation": record.get("interpretation", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.5, 2),
                    "status": record.get("status", "candidate"),
                })
        for record in (self_context.get("position_changes") or []):
            match = relevance(record)
            if match:
                relevant_context["position_changes"].append({
                    "subject": record.get("subject", ""),
                    "predicate": record.get("predicate", ""),
                    "from": record.get("from", {}),
                    "to": record.get("to", {}),
                    "reason_evidence": record.get("reason_evidence", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.65, 2),
                    "status": record.get("status", "observed_change"),
                })
        for record in (self_context.get("position_history") or []):
            match = relevance(record)
            if match:
                relevant_context["position_history"].append({
                    "subject": record.get("subject", ""),
                    "predicate": record.get("predicate", ""),
                    "value": record.get("value", ""),
                    "polarity": record.get("polarity", True),
                    "evidence": record.get("evidence", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.55, 2),
                })
        relevant_context["memory_safety"] = {
            "life_history_deletion": (self_context.get("memory_safety") or {}).get(
                "life_history_deletion", "disabled_by_policy"
            ),
            "automatic_life_pruning": False,
        }
        for record in (self_context.get("decision_patterns") or []):
            match = relevance(record)
            if match:
                relevant_context["decision_patterns"].append({
                    "intent": record.get("intent", ""),
                    "mechanism": record.get("mechanism", ""),
                    "matched_terms": match["matched"],
                    "relevance": round(match["strength"] * 0.5, 2),
                })

        timed_context = [
            item for item in relevant_context["temporal"]
            if item.get("elapsed_since_event_seconds") is not None
        ]
        if timed_context:
            nearest_elapsed = min(
                timed_context, key=lambda item: item["elapsed_since_event_seconds"]
            )["elapsed_since_event_seconds"]
            thoughts.append(
                "Учитываю не только содержание связанного события, но и его возраст: "
                f"с момента временной отметки прошло {nearest_elapsed:.1f} секунд. "
                "Это длительность по системным часам, а не пережитое мной время."
            )

        context_strength = max(
            [item["relevance"] for key in relevant_context
             if isinstance(relevant_context[key], list)
             for item in relevant_context[key] if isinstance(item, dict) and "relevance" in item],
            default=0.0,
        )
        attention_strength = max(
            (
                float(item.get("relevance", 0.0))
                for item in relevant_context.get("attention", {}).get("facts", [])
                if isinstance(item, dict)
            ),
            default=0.0,
        )
        open_interests = [
            item for item in relevant_context.get("sleep_focus", [])
            if isinstance(item, dict)
            and item.get("status") == "open_sleep_question"
            and not item.get("is_conclusion", False)
            and int(item.get("evidence_count", 0) or 0) >= 2
        ]
        sleep_focus_strength = max(
            (float(item.get("relevance", 0.0)) for item in open_interests),
            default=0.0,
        )
        context_strength = max(context_strength, attention_strength, sleep_focus_strength)
        curiosity_interest = relevant_context.get("curiosity")
        if (curiosity_interest and act not in ("question", "command")
                and float(curiosity_interest.get("interest_score", 0.0)) >= 0.62):
            curiosity_score = min(0.86, 0.58 + 0.30 * float(curiosity_interest["interest_score"]))
            scores["ask"] = max(scores.get("ask", 0.0), curiosity_score)
            thoughts.append(
                "Обнаружила необычное пересечение двух сохранённых отношений. "
                "Это не готовый вывод: связь достаточно интересна, чтобы проверить её вопросом."
            )
        # Открытый исследовательский интерес может породить вопрос в текущем диалоге.
        if open_interests and act not in ("question", "command"):
            curiosity_score = min(0.88, 0.48 + 0.42 * sleep_focus_strength)
            scores["ask"] = max(scores.get("ask", 0.0), curiosity_score)
            if curiosity_score > scores.get("acknowledge", 0.0):
                evidence += (
                    " Есть открытая исследовательская тема, связанная с текущей репликой; "
                    "могу задать вопрос из собственного интереса."
                )
            thoughts.append(
                "Проверила открытые темы, которые продолжают меня занимать. "
                "Если одна из них действительно связана с текущим разговором, "
                "могу спросить о ней, не превращая каждый ход в опрос."
            )
        # Одно точное смысловое совпадение может задать направление мысли,
        # но не должно само по себе превращаться в содержательный ответ.
        context_signal = context_strength >= 0.55 or attention_strength >= 0.4
        if context_signal and "continue" in scores:
            # Context is a tie-breaking hint, not a command to pursue an old goal.
            scores["continue"] += min(0.12, 0.04 + context_strength * 0.06)
            evidence += " Есть предметная связь с сохранённым контекстом; её сила зависит от совпадения смысловых опор."
            thoughts.append(
                "Сопоставила текущую смысловую рамку с памятью: "
                f"цели — {len(relevant_context['goals'])}, "
                f"опыт — {len(relevant_context['experiences'])}, "
                f"временные записи — {len(relevant_context['temporal'])}, "
                f"временные выводы сна — {len(relevant_context['temporal_reflections'])}, "
                f"причинные гипотезы сна — {len(relevant_context['causal_reflections'])}, "
                f"отложенные проверки — {len(relevant_context['followups'])}, "
                f"выводы о решениях — {len(relevant_context['decision_reflections'])}, "
                f"изменения прежних позиций — {len(relevant_context['position_changes'])}, "
                f"свидетельства прежних позиций — {len(relevant_context['position_history'])}, "
                f"самонаблюдения — {len(relevant_context['self_reflections'])}, "
                f"поведенческие шаблоны — {len(relevant_context['decision_patterns'])}; "
                f"сильнейшая связь — {context_strength:.2f}. "
                "Кандидатные выводы сохраняют неопределённость; случайное совпадение слова не считается продолжением темы."
            )
        question_focus = None
        if act == "question" and frame is not None:
            target = getattr(frame, "wh_target", None)
            question_focus = {
                "kind": getattr(frame, "wh", None),
                "role": getattr(frame, "wh_role", None),
                "target": getattr(target, "lemma", None) if target is not None else None,
            }
            focus_names = {
                "time": "время или момент события",
                "manner": "способ или характер действия",
                "property": "свойство или признак предмета",
                "place": "место",
                "cause": "причина",
            }
            focus = focus_names.get(question_focus["role"])
            if focus:
                thoughts.append(f"Уточняю, что именно запрашивается: {focus}.")
            if question_focus["target"]:
                thoughts.append(f"Вопрос о признаке относится к «{question_focus['target']}», а не к любому предмету из контекста.")
        # Противоречие с уже известным фактом должно влиять на выбор
        # речевого действия, а не оставаться скрытой заметкой внутри мысли.
        # Условные и вопросительные конструкции не считаются утверждением.
        if (
            frame is not None
            and act == "statement"
            and not hypothetical
            and u is not None
            and hasattr(self.aw, "judge")
        ):
            try:
                for prop in (u.sem.props(frame) or [])[:3]:
                    subject = normalize(getattr(prop, "s", "") or "")
                    relation = str(getattr(prop, "rel", "") or "")
                    target = normalize(getattr(prop, "o", "") or "")
                    if not subject or not relation or not target:
                        continue
                    expected = not bool(getattr(prop, "neg", False))
                    conflict = (
                        self.aw.conflicting_evidence(subject, relation, target)
                        if hasattr(self.aw, "conflicting_evidence") else None
                    )
                    if conflict:
                        scores["ask"] = max(scores.get("ask", 0.0), 0.94)
                        evidence += (
                            " В памяти найдены противоположные свидетельства "
                            "об одном и том же утверждении; не выбираю одно "
                            "по порядку хранения и уточняю условия."
                        )
                        break
                    known, _path, _inferred = self.aw.judge(
                        subject, relation, target
                    )
                    if known is not None and bool(known) != expected:
                        scores["disagree"] = max(scores.get("disagree", 0.0), 0.92)
                        evidence += (
                            " Нашла прямое расхождение с прежним знанием; "
                            "выбираю несогласие и назову основание, а не буду "
                            "маскировать противоречие обычным подтверждением."
                        )
                        break
            except Exception as exc:
                self.core.logger.debug(
                    f"[Разум] оценка стратегии несогласия: {exc}"
                )

        strategy = max(scores, key=scores.get)
        link_kind = str(dialogue_link.get("kind") or "none")
        link_confidence = float(dialogue_link.get("confidence") or 0.0)
        response_intent = {
            "kind": (
                "answer_echo_question"
                if link_kind == "answer_to_echo_question"
                or (
                    link_kind == "possible_answer_to_echo_question"
                    and link_confidence >= 0.6
                )
                else "tentative_answer_echo_question"
                if link_kind == "possible_answer_to_echo_question"
                else "continue_shared_topic"
                if link_kind == "continues_echo_topic"
                else "ordinary_response"
            ),
            "confidence": link_confidence,
            "question_text": (
                previous_echo_text[:500]
                if link_kind in {
                    "answer_to_echo_question",
                    "possible_answer_to_echo_question",
                } else ""
            ),
            "evidence": list(dialogue_link.get("evidence") or [])[:8],
        }
        # Отдельно собираю содержание возможной мысли. Это не готовая реплика:
        # здесь фиксируются только реально разобранные пропозиции и связи,
        # которые уже подтверждены контекстом/памятью.
        response_thought = self._compose_response_thought(
            frame, strategy, dialogue_link, relevant_context
        )
        # Возвращаю собственное предыдущее высказывание к проверке после
        # появления нового контекста. Это оценка согласованности с памятью,
        # а не признание сказанного истинным или ложным.
        if previous_echo_frame is not None and u is not None:
            previous_echo_at = getattr(u, "_last_echo_timestamp", None)
            elapsed_since_previous_echo = None
            try:
                if previous_echo_at is not None:
                    elapsed_since_previous_echo = max(0.0, time.time() - float(previous_echo_at))
            except (TypeError, ValueError):
                previous_echo_at = None
            temporal_frame = {
                "tense": str(getattr(previous_echo_frame, "tense", "") or ""),
                "explicit_time": str(getattr(previous_echo_frame, "time", "") or ""),
                "mood": str(getattr(previous_echo_frame, "mood", "") or ""),
                "conditional": bool(getattr(previous_echo_frame, "mood", "") == "conditional"),
                "elapsed_since_utterance_seconds": (
                    round(elapsed_since_previous_echo, 2)
                    if elapsed_since_previous_echo is not None else None
                ),
                "timestamp_scope": "time_of_last_echo_turn_in_current_process",
            }
            self_review = {
                "speaker": "echo",
                "utterance": previous_echo_text[:500],
                "status": "reviewed",
                "propositions": [],
                "is_truth_certificate": False,
                "utterance_context": temporal_frame,
            }
            try:
                # Parser уже хранит условия, причины, цели и предложные
                # ограничения отдельно от главного предложения. Не теряю их
                # при самопроверке, но пока не использую как фильтр истины.
                assertion_structure = u.sem.operator_expression(previous_echo_frame)
                self_review["assertion_structure"] = self._journal_safe(assertion_structure)
                own_props = u.sem.props(previous_echo_frame) or []
                subclauses = assertion_structure.get("subclauses", {}) if isinstance(assertion_structure, dict) else {}
                condition_context = subclauses.get("condition") if isinstance(subclauses, dict) else None
                has_condition_scope = bool(condition_context) or str(assertion_structure.get("mood", "")) == "conditional"
                has_explicit_time_scope = bool(
                    getattr(previous_echo_frame, "time", None)
                    or temporal_frame.get("explicit_time")
                )
                modal_context = assertion_structure.get("modality", [])
                has_modal_scope = bool(modal_context)
                operator_scope_complete = bool(assertion_structure.get("scope_complete", False))
                for prop in own_props[:4]:
                    subject = normalize(getattr(prop, "s", "") or "")
                    relation = str(getattr(prop, "rel", "") or "")
                    target = normalize(getattr(prop, "o", "") or "")
                    if not subject or not relation or not target:
                        continue
                    negated = bool(getattr(prop, "neg", False))
                    conflict = (
                        self.aw.conflicting_evidence(subject, relation, target)
                        if hasattr(self.aw, "conflicting_evidence") else None
                    )
                    known, path, inferred = self.aw.judge(subject, relation, target)
                    if has_condition_scope:
                        assessment = "conditional_scope_not_comparable_to_unqualified_memory"
                    elif has_explicit_time_scope:
                        assessment = "temporal_scope_not_comparable_to_untimed_memory"
                    elif has_modal_scope and any(
                        item.get("kind") == "embedded_predicate"
                        for item in modal_context if isinstance(item, dict)
                    ):
                        assessment = "embedded_predicate_scope_not_comparable_to_plain_memory"
                    elif has_modal_scope:
                        assessment = "modal_scope_not_comparable_to_plain_memory"
                    elif not operator_scope_complete:
                        assessment = "operator_scope_incomplete"
                    elif conflict:
                        assessment = "conflicting_memory_evidence"
                    elif known is None:
                        assessment = "no_direct_verdict"
                    elif bool(known) == (not negated):
                        assessment = "consistent_with_current_memory"
                    else:
                        assessment = "contradicted_by_current_memory"
                    evidence_records = []
                    try:
                        for fact in (self.aw.facts(subject) or []):
                            fact_relation = str(fact.get("relation") or "").upper()
                            fact_target = normalize(fact.get("target") or "")
                            fact_negative = fact_relation.startswith("NOT_")
                            base_relation = fact_relation[4:] if fact_negative else fact_relation
                            if base_relation != relation or fact_target != target:
                                continue
                            record = {
                                "source": str(fact.get("source") or ""),
                                "provenance": str(fact.get("provenance") or ""),
                                "confidence": round(max(0.0, min(1.0, float(fact.get("confidence", 0.0)))), 3),
                                "polarity": "negative" if fact_negative else "positive",
                                "method": None,
                                "source_text": "",
                                "learned_at": None,
                                "last_updated_at": None,
                            }
                            try:
                                journal_rows = self.db.fetchall(
                                    "SELECT method, source_text, created, updated FROM learning_journal "
                                    "WHERE subject=? AND relation=? AND object=? "
                                    "AND status IN ('active','confirmed') ORDER BY created DESC LIMIT 3",
                                    (normalize(fact.get("source") or ""), fact_relation, fact_target),
                                )
                                if journal_rows:
                                    method, source_text, created, updated = journal_rows[0]
                                    record.update({
                                        "method": str(method or ""),
                                        "source_text": str(source_text or "")[:300],
                                        "learned_at": float(created) if created is not None else None,
                                        "last_updated_at": float(updated) if updated is not None else None,
                                    })
                            except Exception:
                                pass
                            evidence_records.append(record)
                            if len(evidence_records) >= 6:
                                break
                    except Exception:
                        evidence_records = []
                    methods = sorted({item["method"] for item in evidence_records if item.get("method")})
                    sources = sorted({item["source"] for item in evidence_records if item.get("source")})
                    provenances = sorted({item["provenance"] for item in evidence_records if item.get("provenance")})
                    self_review["propositions"].append({
                        "subject": subject,
                        "relation": relation,
                        "target": target,
                        "negated": negated,
                        "proposition_time": str(getattr(prop, "time", "") or ""),
                        "assessment": assessment,
                        "context_applicability": {
                            "conditional_context_present": has_condition_scope,
                            "condition_structure": condition_context,
                            "explicit_time_context_present": has_explicit_time_scope,
                            "modal_context_present": has_modal_scope,
                            "modal_operators": modal_context,
                            "operator_scope_complete": operator_scope_complete,
                            "memory_verdict_suppressed": bool(
                                has_condition_scope or has_explicit_time_scope
                                or has_modal_scope or not operator_scope_complete
                            ),
                        },
                        "memory_path": list(path or []),
                        "memory_is_inferred": bool(inferred),
                        "evidence_records": evidence_records,
                        "comparison_limits": {
                            "meaning": "compared_by_normalized_subject_relation_target_only",
                            "scope_and_conditions": (
                                "condition_context_blocks_unqualified_memory_verdict"
                                if has_condition_scope
                                else "modal_context_blocks_plain_memory_verdict"
                                if has_modal_scope
                                else "captured_but_not_fully_evaluated"
                            ),
                            "time": (
                                "explicit_time_context_blocks_untimed_memory_verdict"
                                if has_explicit_time_scope
                                else "elapsed_since_previous_echo_turn_available"
                                if elapsed_since_previous_echo is not None
                                else "previous_utterance_timestamp_unavailable"
                            ),
                        },
                        "possible_difference_signals": {
                            "multiple_learning_methods": len(methods) > 1,
                            "multiple_sources": len(sources) > 1,
                            "multiple_provenances": len(provenances) > 1,
                            "learning_methods": methods,
                            "sources": sources,
                            "provenances": provenances,
                        },
                        "cause_of_disagreement": "undetermined",
                        "requires_reconsideration": assessment in {
                            "contradicted_by_current_memory",
                            "conflicting_memory_evidence",
                        },
                    })
                if not self_review["propositions"]:
                    self_review["status"] = "no_structured_propositions"
            except Exception as exc:
                self_review["status"] = "assessment_failed"
                self.core.logger.debug(f"[Самопроверка речи] {exc}")
            response_thought["self_speech_review"] = self._journal_safe(self_review)
        response_thought["response_intent"] = self._journal_safe(response_intent)
        if response_thought.get("propositions"):
            thoughts.append(
                "Собрала содержание ответа отдельно от его словесной формы: "
                f"{len(response_thought['propositions'])} смысловых опор. "
                "Теперь их можно выразить, не подменяя мысль заготовленной фразой."
            )
        thoughts.append("Основание выбора: " + evidence)
        thoughts.append(f"Шаг 5. Выбираю тип реакции «{strategy}»; формулировка будет построена одним проходом.")
        return {"phase": "pre_answer", "strategy": strategy, "alternatives": list(scores),
                "candidate_scores": scores, "explicit_goal": act in ("question", "command"),
                "history_size": len(history), "context_overlap": round(overlap, 3),
                "dialogue_link": self._journal_safe(dialogue_link),
                "previous_echo_speech_act": self._journal_safe(previous_echo_speech_act),
                "response_intent": self._journal_safe(response_intent),
                "question_focus": self._journal_safe(question_focus),
                "hypothetical": hypothetical,
                "previous_echo_text": previous_echo_text[:500] if dialogue_link["kind"] != "none" else "",
                "context_relevance": self._journal_safe(relevant_context),
                "response_thought": self._journal_safe(response_thought),
                "energy_at_decision": round(energy, 3), "valence_at_decision": round(valence, 3),
                "mood_at_decision": mood, "time_context": time_context,
                "self_context": self_context, "thoughts": thoughts}


    def _compose_response_thought(self, frame, strategy: str,
                                  dialogue_link: Dict, relevant_context: Dict) -> Dict:
        """Build a structured meaning candidate before verbalization.

        This is deliberately not a free-form language generator. It records
        the semantic material available for a response and its evidence, so
        later stages can compose wording without inventing a conclusion.
        """
        result = {
            "kind": "semantic_response_candidate",
            "strategy": strategy,
            "propositions": [],
            "dialogue_link": self._journal_safe(dialogue_link or {}),
            "memory_links": [],
            "can_compose": False,
            "limitations": [],
        }
        u = getattr(self.core, "understanding", None)
        if frame is None or u is None:
            result["limitations"].append("semantic_frame_unavailable")
            return result
        comparison_constraints = []
        try:
            expression = u.sem.operator_expression(frame)
            subclauses = expression.get("subclauses", {})
            if getattr(frame, "mood", "indicative") == "conditional":
                comparison_constraints.append("conditional_scope")
            if isinstance(subclauses, dict) and subclauses:
                comparison_constraints.extend(
                    "clause_scope:" + str(role) for role in subclauses
                )
            operators = expression.get("modality", [])
            if operators:
                comparison_constraints.extend(
                    "operator_scope:" + str(item.get("kind") or "unknown")
                    for item in operators if isinstance(item, dict)
                )
            if expression.get("operator_scope"):
                comparison_constraints.append("negation_scope")
            if not expression.get("scope_complete", True):
                comparison_constraints.append("incomplete_operator_scope")
            if getattr(frame, "time", None):
                comparison_constraints.append("explicit_time_scope")
            if any(
                role in ("time", "temporal", "duration", "frequency")
                for role, _prep, _anchor, _target
                in (getattr(frame, "adjuncts", []) or [])
            ):
                comparison_constraints.append("temporal_adjunct_scope")
        except Exception:
            expression = {}
            comparison_constraints.append("semantic_scope_unavailable")
        comparison_safe = not comparison_constraints

        def scope_signature(candidate_frame):
            candidate_expression = u.sem.operator_expression(candidate_frame)
            if not candidate_expression.get("scope_complete", True):
                return None
            temporal_adjuncts = [
                {
                    "role": role,
                    "preposition": prep,
                    "anchor": (
                        u.sem.node(anchor)
                        if anchor is not None and getattr(anchor, "kind", None) != "wh"
                        else None
                    ),
                    "target": (
                        u.sem.node(target)
                        if target is not None and getattr(target, "kind", None) != "wh"
                        else None
                    ),
                }
                for role, prep, anchor, target
                in (getattr(candidate_frame, "adjuncts", []) or [])
                if role in ("time", "temporal", "duration", "frequency")
            ]
            def remove_surface_positions(value):
                if isinstance(value, dict):
                    return {
                        key: remove_surface_positions(item)
                        for key, item in value.items()
                        if key != "surface" and not key.endswith("_index")
                    }
                if isinstance(value, list):
                    return [remove_surface_positions(item) for item in value]
                return value

            descriptor = {
                "mood": getattr(candidate_frame, "mood", "indicative"),
                "time": str(getattr(candidate_frame, "time", "") or ""),
                "modality": candidate_expression.get("modality", []),
                "subclauses": candidate_expression.get("subclauses", {}),
                "operator_scope": candidate_expression.get("operator_scope", []),
                "scope_complete": candidate_expression.get("scope_complete", True),
                "expression": candidate_expression.get("expression", {}),
                "temporal_adjuncts": temporal_adjuncts,
            }
            return json.dumps(
                self._journal_safe(remove_surface_positions(descriptor)),
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            )

        def scope_relation(left_signature, right_signature):
            """Return only relations proven by parsed structure; otherwise unknown."""
            if not left_signature or not right_signature:
                return "unknown"
            if left_signature == right_signature:
                return "exact_match"
            try:
                left = json.loads(left_signature)
                right = json.loads(right_signature)
                def polarity(value, path=()):
                    out = []
                    if isinstance(value, dict):
                        for key, item in sorted(value.items()):
                            if key == "negated" and isinstance(item, bool):
                                out.append((path + (key,), item))
                            else:
                                out.extend(polarity(item, path + (key,)))
                    elif isinstance(value, list):
                        for index, item in enumerate(value):
                            out.extend(polarity(item, path + (index,)))
                    return out
                def shape(value):
                    if isinstance(value, dict):
                        return {key: shape(item) for key, item in value.items() if key != "negated"}
                    if isinstance(value, list):
                        return [shape(item) for item in value]
                    return value
                lp, rp = polarity(left), polarity(right)
                if lp and rp and shape(left) == shape(right):
                    if [x[0] for x in lp] == [x[0] for x in rp] and any(x[1] != y[1] for x, y in zip(lp, rp)):
                        return "explicit_polarity_conflict"
            except Exception:
                pass
            return "unknown"

        scope_relation_observations = []
        try:
            current_scope_signature = scope_signature(frame)
        except Exception:
            current_scope_signature = None
            comparison_safe = False
            comparison_constraints.append("semantic_scope_unavailable")

        def proposition_scope_matches_memory(subject, relation, target, negated):
            stored_relation = str(relation or "").upper()
            if negated and not stored_relation.startswith("NOT_"):
                stored_relation = "NOT_" + stored_relation
            try:
                observations = self.aw.observations(
                    subject, stored_relation, target, limit=12
                ) if target is not None else self.aw.observations(
                    subject, stored_relation, None, limit=12
                )
            except Exception:
                observations = []
            parsed_signatures = []
            for observation in observations:
                source_text = str(observation.get("source_text") or "").strip()
                if not source_text:
                    continue
                try:
                    remembered_frame = u.sem.parser.parse(source_text)
                    if remembered_frame is not None:
                        remembered_signature = scope_signature(remembered_frame)
                        if remembered_signature is not None:
                            parsed_signatures.append(remembered_signature)
                            scope_relation_observations.append({"relation": scope_relation(current_scope_signature, remembered_signature), "source_text": source_text[:300]})
                except Exception:
                    continue
            if parsed_signatures:
                return bool(
                    current_scope_signature is not None
                    and current_scope_signature in parsed_signatures
                )
            # Старые записи без исходного текста совместимы только с обычным
            # неограниченным утверждением. Для ограниченного контекста основание
            # сопоставления должно быть восстановлено из самого свидетельства.
            return comparison_safe and not observations

        result["comparison_scope"] = {
            "safe_for_unqualified_memory": comparison_safe,
            "constraints": list(dict.fromkeys(comparison_constraints)),
            "matching_rule": "exact_structural_scope_match",
            "observed_relations": scope_relation_observations[:12],
            "supported_relations": ["exact_match", "explicit_polarity_conflict", "unknown"],
            "not_yet_supported": ["partial_overlap", "subset", "numeric_or_temporal_interval_disjointness"],
        }
        if not comparison_safe:
            result["limitations"].append(
                "memory_comparison_deferred_until_matching_observation_scope_is_found"
            )
        if strategy not in ("continue", "align", "answer", "acknowledge", "ask", "disagree"):
            result["limitations"].append("strategy_does_not_call_for_contentful_continuation")
            return result
        try:
            props = u.sem.props(frame)
        except Exception:
            props = []
            result["limitations"].append("proposition_extraction_failed")
        for prop in (props or [])[:3]:
            subject = normalize(getattr(prop, "s", "") or "")
            relation = str(getattr(prop, "rel", "") or "")
            target = normalize(getattr(prop, "o", "") or "")
            if not subject or not relation:
                continue
            proposition = {
                "subject": subject,
                "relation": relation,
                "target": target,
                "negated": bool(getattr(prop, "neg", False)),
                "source": "current_user_utterance",
            }
            proposition["comparison_safe"] = proposition_scope_matches_memory(
                subject, relation, None, proposition["negated"]
            ) if target else False
            result["propositions"].append(proposition)
            # Свобода позиции требует не только права согласиться, но и
            # способности заметить уже известное противоречие. Сверяем
            # утверждение с памятью, не переписывая ни память, ни слова человека.
            if proposition["comparison_safe"] and target and hasattr(self.aw, "judge"):
                try:
                    known, path, inferred = self.aw.judge(
                        subject, relation, target
                    )
                    if inferred and not comparison_safe:
                        known = None
                    if known is not None:
                        remembered_relation = (
                            relation if bool(known)
                            else "NOT_" + relation
                        )
                        if not proposition_scope_matches_memory(
                            subject, remembered_relation, target, False
                        ):
                            known = None
                    expected = not proposition["negated"]
                    if known is not None and bool(known) != expected:
                        result.setdefault("disagreements", []).append({
                            "subject": subject,
                            "relation": relation,
                            "target": target,
                            "known_verdict": bool(known),
                            "known_path": list(path or []),
                            "known_is_inferred": bool(inferred),
                            "user_verdict": expected,
                        })
                    elif known is not None:
                        # Совпадение тоже является результатом сопоставления:
                        # сохраняю его отдельно от простого пересказа реплики.
                        # Источник знания не приравнивается к независимому доказательству.
                        result.setdefault("agreements", []).append({
                            "subject": subject,
                            "relation": relation,
                            "target": target,
                            "known_verdict": bool(known),
                            "known_path": list(path or []),
                            "known_is_inferred": bool(inferred),
                            "user_verdict": expected,
                        })
                except Exception:
                    # Ошибка проверки не должна блокировать обычный диалог.
                    pass
        matched_scope_propositions = [
            {
                "subject": item["subject"],
                "relation": item["relation"],
                "target": item["target"],
            }
            for item in result["propositions"] if item.get("comparison_safe")
        ]
        deferred_scope_propositions = [
            {
                "subject": item["subject"],
                "relation": item["relation"],
                "target": item["target"],
            }
            for item in result["propositions"] if not item.get("comparison_safe")
        ]
        result["comparison_scope"]["matched_propositions"] = matched_scope_propositions
        result["comparison_scope"]["deferred_propositions"] = deferred_scope_propositions
        if matched_scope_propositions and not comparison_safe:
            result["limitations"] = [
                item for item in result["limitations"]
                if item != "memory_comparison_deferred_until_matching_observation_scope_is_found"
            ]
            result["limitations"].append(
                "only_propositions_with_exact_observation_scope_match_are_compared"
            )

        # Memory candidates remain references with provenance/status; they are
        # not promoted into claims merely because their vocabulary overlaps.
        for key in ("experiences", "temporal", "causal_reflections",
                    "decision_reflections", "position_changes"):
            for item in (relevant_context or {}).get(key, [])[:2]:
                result["memory_links"].append({
                    "kind": key,
                    "matched_terms": list(item.get("matched_terms") or [])[:5],
                    "status": item.get("status", "candidate"),
                    "relevance": item.get("relevance", 0.0),
                })
        # Вопросы из сна возвращаются как незакрытые исследовательские темы.
        # Их исходные свидетельства остаются приложенными и не становятся выводом.
        for focus in (relevant_context or {}).get("sleep_focus", [])[:4]:
            if not isinstance(focus, dict):
                continue
            result["memory_links"].append({
                "kind": "sleep_focus",
                "focus_key": str(focus.get("focus_key") or ""),
                "subject": str(focus.get("subject") or ""),
                "relation": str(focus.get("relation") or ""),
                "focus_type": str(focus.get("type") or ""),
                "evidence_count": int(focus.get("evidence_count") or 0),
                "evidence": [
                    {
                        "object": str(item.get("object") or ""),
                        "source_text": str(item.get("source_text") or "")[:500],
                        "observation_id": item.get("observation_id"),
                    }
                    for item in (focus.get("evidence") or [])[:6]
                    if isinstance(item, dict)
                ],
                "user_responses": [
                    {
                        "text": str(item.get("text") or "")[:1000],
                        "status": str(item.get("status") or "pending_reflection"),
                        "received_at": item.get("received_at"),
                    }
                    for item in (focus.get("user_responses") or [])[-5:]
                    if isinstance(item, dict)
                ],
                "matched_terms": list(focus.get("matched_terms") or [])[:8],
                "relevance": round(max(0.0, min(1.0, float(focus.get("relevance", 0.0)))), 3),
                "status": "open_sleep_question",
                "is_conclusion": False,
            })
        curiosity = (relevant_context or {}).get("curiosity")
        if isinstance(curiosity, dict) and curiosity.get("status") == "open":
            result["memory_links"].append({
                "kind": "curiosity_interest",
                "interest_key": str(curiosity.get("interest_key") or ""),
                "anchor": str(curiosity.get("anchor") or ""),
                "bridge_kind": str(curiosity.get("bridge_kind") or ""),
                "evidence": self._journal_safe(curiosity.get("evidence") or []),
                "question": str(curiosity.get("question") or ""),
                "interest_score": float(curiosity.get("interest_score", 0.0)),
                "status": "open",
                "is_conclusion": False,
            })
        # Факты, найденные системой внимания, становятся доступными как
        # свидетельства для дальнейшего рассуждения. Само совпадение понятий
        # не делает их истинными и не превращает их в вывод по текущей реплике.
        attention_context = (relevant_context or {}).get("attention", {})
        seen_attention = set()
        if isinstance(attention_context, dict):
            for fact in attention_context.get("facts", [])[:5]:
                if not isinstance(fact, dict):
                    continue
                source = normalize(fact.get("source", "") or "")
                relation = str(fact.get("relation", "") or "").strip()
                target = normalize(fact.get("target", "") or "")
                if not source or not relation or not target:
                    continue
                identity = (source, relation.upper(), target)
                if identity in seen_attention:
                    continue
                seen_attention.add(identity)
                try:
                    confidence = float(fact.get("confidence", 0.0))
                except (TypeError, ValueError):
                    confidence = 0.0
                result["memory_links"].append({
                    "kind": "attention_graph_fact",
                    "subject": source,
                    "relation": relation,
                    "target": target,
                    "confidence": round(max(0.0, min(1.0, confidence)), 3),
                    "status": "retrieved_evidence",
                    "matched_terms": list(fact.get("matched_terms") or [])[:8],
                    "relevance": round(max(0.0, min(1.0, float(fact.get("relevance", 0.0)))), 3),
                    "is_conclusion": False,
                })
        # Ищу не тему для разговора, а конкретный пробел в основании:
        # текущее утверждение расходится с извлечённым свидетельством по тому же
        # участнику и отношению. Различие может объясняться условиями, поэтому
        # оно создаёт вопрос для проверки, а не автоматическое опровержение.
        inquiry_candidates = []
        if any(item.get("comparison_safe") for item in result["propositions"]):
            for proposition in result["propositions"]:
                if not proposition.get("comparison_safe"):
                    continue
                subject = normalize(proposition.get("subject", ""))
                relation = str(proposition.get("relation", "") or "").upper()
                target = normalize(proposition.get("target", ""))
                if not subject or not relation or not target:
                    continue
                current_polarity = not bool(proposition.get("negated", False))
                for evidence in result["memory_links"]:
                    if evidence.get("kind") != "attention_graph_fact":
                        continue
                    if normalize(evidence.get("subject", "")) != subject:
                        continue
                    evidence_relation = str(evidence.get("relation", "") or "").upper()
                    evidence_polarity = not evidence_relation.startswith("NOT_")
                    base_relation = evidence_relation[4:] if not evidence_polarity else evidence_relation
                    if base_relation != relation:
                        continue
                    evidence_target = normalize(evidence.get("target", ""))
                    if not evidence_target:
                        continue
                    if not proposition_scope_matches_memory(
                        subject, base_relation, evidence_target,
                        not evidence_polarity,
                    ):
                        continue
                    differs = (
                        evidence_target != target
                        or evidence_polarity != current_polarity
                    )
                    if not differs:
                        continue
                    try:
                        confidence = float(evidence.get("confidence", 0.0))
                        relevance = float(evidence.get("relevance", 0.0))
                    except (TypeError, ValueError):
                        continue
                    if confidence < 0.55 or relevance < 0.35:
                        continue
                    same_target = evidence_target == target
                    same_polarity = evidence_polarity == current_polarity
                    # Это не готовые объяснения, а конкурирующие модели ситуации.
                    # Каждая остаётся непроверенной, пока не появится различающее
                    # свидетельство. Тип проверки выводится из структуры расхождения.
                    if same_target and not same_polarity:
                        hypotheses = [
                            {
                                "kind": "scope_dependent_difference",
                                "status": "unverified",
                                "required_evidence": "conditions_for_each_observation",
                            },
                            {
                                "kind": "evidence_revision",
                                "status": "unverified",
                                "required_evidence": "which_observation_should_be_revised",
                            },
                        ]
                        next_test = "compare_scope"
                    elif not same_target and same_polarity:
                        hypotheses = [
                            {
                                "kind": "coexisting_values",
                                "status": "unverified",
                                "required_evidence": "whether_both_values_can_apply",
                            },
                            {
                                "kind": "different_cases_or_conditions",
                                "status": "unverified",
                                "required_evidence": "case_or_condition_boundary",
                            },
                            {
                                "kind": "evidence_revision",
                                "status": "unverified",
                                "required_evidence": "which_observation_should_be_revised",
                            },
                        ]
                        next_test = "test_joint_compatibility"
                    else:
                        hypotheses = []
                        next_test = "no_distinguishing_test"
                    inquiry_candidates.append({
                        "kind": "unresolved_evidence_difference",
                        "subject": subject,
                        "relation": relation,
                        "current": {
                            "target": target,
                            "polarity": current_polarity,
                            "source": "current_user_utterance",
                            "initial_trust": TRUST["statement"][0],
                        },
                        "remembered": {
                            "target": evidence_target,
                            "polarity": evidence_polarity,
                            "source": "retrieved_memory",
                            "confidence": round(confidence, 3),
                            "relevance": round(relevance, 3),
                        },
                        "comparison": {
                            "same_target": same_target,
                            "same_polarity": same_polarity,
                            "same_subject": True,
                            "same_relation": True,
                        },
                        "hypotheses": hypotheses,
                        "next_test": next_test,
                        "status": "unresolved",
                        "truth_assessed": False,
                    })
                    if len(inquiry_candidates) >= 2:
                        break
                if len(inquiry_candidates) >= 2:
                    break
            # Точное противоречие может быть известно MemoryAwareness, но
            # не попасть в выборку внимания. Добавляю его прямо из памяти:
            # обе полярности уже сохранены, поэтому это вопрос о согласовании
            # свидетельств, а не повод объявлять одно из них ложным.
            for proposition in result["propositions"]:
                if not proposition.get("comparison_safe"):
                    continue
                subject = normalize(proposition.get("subject", ""))
                relation = str(proposition.get("relation", "") or "").upper()
                target = normalize(proposition.get("target", ""))
                if not subject or not relation or not target:
                    continue
                try:
                    conflict = self.aw.conflicting_evidence(subject, relation, target)
                except Exception:
                    conflict = None
                if not conflict:
                    continue
                current_polarity = not bool(proposition.get("negated", False))
                remembered_facts = (
                    conflict.get("negative", [])
                    if current_polarity else conflict.get("positive", [])
                )
                if not remembered_facts:
                    continue
                remembered_relation = "NOT_" + relation if current_polarity else relation
                remembered_source = str(conflict.get("node") or subject)
                if not proposition_scope_matches_memory(
                    remembered_source, remembered_relation, target, False
                ):
                    continue
                already_added = any(
                    item.get("subject") == subject
                    and item.get("relation") == relation
                    and (item.get("current") or {}).get("target") == target
                    and bool((item.get("remembered") or {}).get("polarity")) != current_polarity
                    for item in inquiry_candidates
                )
                if already_added:
                    continue
                remembered = remembered_facts[0]
                inquiry_candidates.append({
                    "kind": "unresolved_evidence_difference",
                    "subject": subject,
                    "relation": relation,
                    "current": {
                        "target": target,
                        "polarity": current_polarity,
                        "source": "current_user_utterance",
                        "initial_trust": TRUST["statement"][0],
                    },
                    "remembered": {
                        "target": normalize(remembered.get("target", target)) or target,
                        "polarity": not current_polarity,
                        "source": str(remembered.get("provenance") or "retrieved_memory"),
                        "confidence": remembered.get("confidence"),
                        "relevance": 1.0,
                    },
                    "comparison": {
                        "same_target": True,
                        "same_polarity": False,
                        "same_subject": True,
                        "same_relation": True,
                    },
                    "hypotheses": [
                        {
                            "kind": "scope_dependent_difference",
                            "status": "unverified",
                            "required_evidence": "conditions_for_each_observation",
                        },
                        {
                            "kind": "evidence_revision",
                            "status": "unverified",
                            "required_evidence": "which_observation_should_be_revised",
                        },
                    ],
                    "next_test": "compare_scope",
                    "status": "unresolved",
                    "truth_assessed": False,
                })
                if len(inquiry_candidates) >= 2:
                    break
        result["inquiry_candidates"] = inquiry_candidates

        # Прямой вывод по двум основаниям: текущая посылка о категории
        # плюс уже сохранённое свойство/умение/место этой категории.
        # Кандидат остаётся только в плане ответа: память не изменяется.
        if (
            any(item.get("comparison_safe") for item in result["propositions"])
            and getattr(frame, "act", None) not in ("question", "command")
        ):
            for premise in result["propositions"]:
                if not premise.get("comparison_safe"):
                    continue
                if premise["relation"] != "IS_A" or premise["negated"]:
                    continue
                subject, category = premise["subject"], premise["target"]
                if not subject or not category:
                    continue
                categories = [category]
                try:
                    categories.extend(
                        parent for parent, _ in self.aw.ancestors(category, depth=3)
                    )
                except Exception:
                    pass
                seen_candidates = set()
                for category_index, holder in enumerate(categories):
                    try:
                        known_facts = self.aw.facts(holder)
                    except Exception:
                        known_facts = []
                    for fact in known_facts:
                        if normalize(fact.get("source", "") or "") != normalize(holder):
                            continue
                        relation = str(fact.get("relation", "")).upper()
                        if relation not in ("IS_A", "HAS_PROPERTY", "CAN_DO", "LOCATED_IN"):
                            continue
                        target = normalize(fact.get("target", "") or "")
                        if not target:
                            continue
                        if not proposition_scope_matches_memory(
                            holder, relation, target, relation.startswith("NOT_")
                        ):
                            continue
                        key = (relation, target)
                        if key in seen_candidates:
                            continue
                        seen_candidates.add(key)
                        # Текущая посылка ещё не записана в граф во время
                        # prepare_dialogue. Поэтому проверяем её явно, а не
                        # вызываем judge(), который пока не видит эту связь.
                        nearer_nodes = [subject] + categories[:category_index]
                        try:
                            # Ближайшее правило перекрывает более общее:
                            # частное отрицание/утверждение не должно теряться
                            # при подъёме по цепочке категорий.
                            overridden = any(
                                self.aw._has(node, relation, target)
                                or self.aw._has(node, "NOT_" + relation, target)
                                for node in nearer_nodes
                            )
                        except Exception:
                            continue
                        if overridden:
                            continue
                        try:
                            source_confidence, source_reason = self.source(
                                holder, relation, target
                            )
                        except Exception:
                            source_confidence, source_reason = TRUST["self_formed"]
                        # Вывод не может быть надёжнее ни источника, ни самого
                        # сохранённого факта. Иначе слабое внешнее сведение
                        # искусственно усиливалось бы при наследовании категории.
                        try:
                            fact_confidence = float(
                                fact.get("confidence", source_confidence)
                            )
                        except (TypeError, ValueError):
                            fact_confidence = source_confidence
                        effective_confidence = min(
                            0.85, source_confidence, fact_confidence
                        )
                        confidence = round(effective_confidence * 0.9, 3)
                        conclusion = {
                            "subject": subject,
                            "relation": relation,
                            "target": target,
                            "rule": "IS_A_INHERITANCE",
                            "premise": {
                                "subject": subject,
                                "relation": "IS_A",
                                "target": category,
                                "source": "current_user_utterance",
                                "confidence": TRUST["statement"][0],
                            },
                            "inherited_from": holder,
                            "inherited_fact": {
                                "subject": holder,
                                "relation": relation,
                                "target": target,
                                "source_reason": source_reason,
                                "confidence": fact_confidence,
                                "provenance": fact.get("provenance", ""),
                            },
                            "path": [subject] + categories[:category_index + 1],
                            "confidence": confidence,
                            "status": "candidate",
                            "stored_as_fact": False,
                        }
                        # Если память уже содержит контрпримеры к унаследованному
                        # свойству, вывод требует проверки условий, а не переноса
                        # свойства на новый объект без оговорки.
                        try:
                            conclusion["exception_evidence"] = self.exceptions(conclusion)
                        except Exception:
                            conclusion["exception_evidence"] = []
                        result.setdefault("derived_conclusions", []).append(conclusion)
                        if len(result["derived_conclusions"]) >= 2:
                            break
                    if len(result.get("derived_conclusions", [])) >= 2:
                        break
                if result.get("derived_conclusions"):
                    break

        result["can_compose"] = bool(
            result["propositions"] or result.get("derived_conclusions")
        )
        if not result["propositions"]:
            result["limitations"].append("no_grounded_proposition_to_express")
        if result["memory_links"]:
            result["limitations"].append(
                "memory_links_are_contextual_hints_not_new_factual_conclusions"
            )
        return result


    # ─── Разбор диалогового ответа ───────────────────────────────
    def think_dialogue(self, user_text: str, reply: str, action) -> Dict:
        """Осмысляет разговорный ход, не предполагая, что у каждой реплики есть цель."""
        thoughts: List[str] = []
        u = getattr(self.core, "understanding", None)
        frame = reply_frame = None
        if u is not None:
            try:
                frame = u.sem.parser.parse(user_text)
                reply_frame = u.sem.parser.parse(reply)
            except Exception:
                frame = reply_frame = None

        mechanism = action.mechanism
        intent = action.intent
        explicit_goal = False
        mode = "open_exchange"

        if frame is None:
            thoughts.append("Смысловая рамка не построена. Не буду угадывать намерение собеседника.")
        elif frame.act == "question":
            mode, explicit_goal = "question", True
            target = frame.subj.lemma if frame.subj and frame.subj.lemma else ""
            if frame.obj and frame.obj.lemma:
                target = (target + " " + frame.obj.lemma).strip()
            detail = ", ".join(x for x in (frame.wh, frame.wh_role, frame.pred, target) if x)
            thoughts.append("Собеседник задал вопрос" + (f" ({detail})" if detail else "") +
                            ". Нужно ответить на него, но не обязательно расширять разговор без повода.")
        elif frame.act == "command":
            mode, explicit_goal = "request", True
            detail = ", ".join(x for x in (frame.pred, frame.xcomp) if x)
            thoughts.append("Собеседник попросил о действии" + (f" ({detail})" if detail else "") +
                            ". Просьба задаёт направление ответа, если она понятна и выполнима.")
        elif mechanism == "social" or intent in ("react", "support"):
            mode = "social_contact"
            thoughts.append("Это может быть обычный социальный обмен: приветствие, реакция, шутка или поддержание контакта. Не нужно искать в нём скрытую задачу.")
        elif mechanism in ("dialogue", "core") and not action.claims:
            mode = "open_exchange"
            thoughts.append("Явной задачи или вопроса не видно. Это не ошибка разговора: можно просто откликнуться на сказанное и оставить пространство для продолжения.")
        else:
            detail = ", ".join(x for x in (frame.subj.lemma if frame.subj else "", frame.pred) if x)
            thoughts.append("Это сообщение" + (f" ({detail})" if detail else "") +
                            ". Оно может быть просто обменом мыслями; цель не следует приписывать без основания.")

        history = list(getattr(u, "history", []) or []) if u is not None else []
        if history:
            thoughts.append(f"В рабочем контексте есть {len(history)} сохранённых реплик. Проверю, зависит ли нынешняя фраза от них, но не буду считать любую новую тему продолжением старой.")
        else:
            thoughts.append("Предыдущие реплики в рабочей истории не обнаружены. Неоднозначные ссылки пока нельзя уверенно разрешить по контексту.")

        description = MECHANISMS.get(mechanism, ("answer", "неизвестный механизм"))[1]
        thoughts.append(f"Фактически выбранный путь ответа: {description}.")
        if mechanism == "admit":
            thoughts.append("Недостаток знаний лучше признать, чем заполнять догадкой.")
        elif mechanism in ("ask_unknown", "plan"):
            thoughts.append("Я выбрала уточнение или последовательное объяснение; это уместно только если собеседнику действительно нужно продолжение.")
        elif mechanism == "social":
            thoughts.append("В таком обмене важнее естественный отклик, чем демонстрация рассуждений.")
        elif action.claims:
            thoughts.append("В ответе есть проверяемые утверждения; их фактическая надёжность рассматривается отдельно.")
        else:
            thoughts.append("В ответе нет выделенных фактических утверждений. Это нормально для обычного разговора; численную уверенность здесь оценивать незачем.")

        if not (reply or "").strip():
            thoughts.append("Ответ пустой: ход нельзя считать завершённым.")
        elif reply_frame is not None and reply_frame.act == "question":
            thoughts.append("Моя реплика содержит вопрос. Он может поддержать обмен, но не должен автоматически превращать беседу в опрос.")
        else:
            thoughts.append("Ответ сформирован. Проверка фактов сама по себе не говорит, насколько естественно он продолжает разговор.")

        if not explicit_goal:
            thoughts.append("Явная цель не установлена. Не стану выдумывать её: достаточно понять контекст и ответить соразмерно.")
        return {"thoughts": thoughts, "mode": mode, "explicit_goal": explicit_goal,
                "frame": frame, "reply_frame": reply_frame, "history_size": len(history)}


    def repair_unresolved_reply(self, user_text: str, reply: str, action) -> str:
        """Replace the generic 'tell me more / I'll remember' escape with a context-aware
        conversational response. It must not invent an answer or turn every message into a lesson."""
        raw = (reply or "").strip()
        generic_markers = (
            "я не нашла фактов про это",
            "расскажи подробнее — я запомню",
        )
        if not raw or not any(marker in raw.casefold() for marker in generic_markers):
            return reply

        u = getattr(self.core, "understanding", None)
        frame = None
        if u is not None:
            try:
                resolved = u.resolve(user_text)
                frame = u.sem.parser.parse(resolved)
            except Exception:
                frame = None

        def clean(value):
            value = str(value or "").strip()
            return value.strip(" \t.,!?;:«»\"'")

        topic_parts = []
        if frame is not None:
            for ref in (getattr(frame, "wh_target", None),
                        getattr(frame, "obj", None),
                        getattr(frame, "subj", None),
                        getattr(frame, "nominal", None)):
                lemma = clean(getattr(ref, "lemma", "") if ref is not None else "")
                if lemma and lemma.casefold() not in {x.casefold() for x in topic_parts}:
                    topic_parts.append(lemma)
            pred = clean(getattr(frame, "pred", ""))
            if pred and pred.casefold() not in {x.casefold() for x in topic_parts}:
                topic_parts.append(pred)
        topic = " ".join(topic_parts[:3])

        # A direct question deserves an honest, specific limitation, not an
        # unrelated statement that the system failed to find a database fact.
        if frame is not None and getattr(frame, "act", None) == "question":
            if topic:
                return (f"Я пока не могу надёжно ответить на вопрос про «{topic}». "
                        "Не хочу придумывать. Можешь уточнить, какую именно сторону разобрать?")
            return ("Я пока не знаю ответа и не хочу его выдумывать. "
                    "Можешь немного уточнить, что именно тебя интересует?")

        # Open conversation is not an implicit teaching command. Acknowledge
        # the actual topic and invite continuation without claiming it was learned.
        if topic:
            return (f"Ты говоришь о «{topic}». Я пока не уверена, что правильно уловила "
                    "главную мысль. Что в этом для тебя самое интересное?")
        return ("Я услышала тебя, но пока не уловила, к чему ты ведёшь. "
                "Продолжишь мысль?")


    # ─── Сам внутренний диалог ──────────────────────────────────
    def think(self, claims: List[Dict]) -> Dict:
        thoughts: List[str] = []
        notes: List[str] = []
        confidence = 1.0
        weakest: Optional[str] = None
        for c in claims[:3]:
            if c.get("verdict") is None:
                continue
            first = self.aw._say(c["s"], c["rel"], c["o"], c.get("verdict", True))
            thoughts.append(f"Первое, что пришло в голову: {first}. Проверю себя.")
            conf = 1.0
            for s, rel, o in self.links(c):
                positive = not rel.startswith("NOT_")
                base = rel[4:] if not positive else rel
                trust, why = self.source(s, rel, o)
                link = self.aw._say(s, base, o, positive)
                thoughts.append(f"Откуда я знаю, что {link}? — {why}.")
                conf *= trust
                if weakest is None or trust < weakest[0]:
                    weakest = (trust, f"что {link}, — {why}")
            exc = self.exceptions(c)
            if exc:
                holder = (c.get("path") or [c["s"]])[-1]
                verdict = c.get("verdict", True)
                said = "; ".join(self.aw._say(x, c["rel"], c["o"], not verdict) for x in exc)
                thoughts.append(f"А нет ли исключений среди «{holder}»? — Есть: {said}.")
                notes.append(f"Но так бывает не всегда: {said}. Про {self.aw._form(c['s'], 'accs')} "
                             f"мне прямо не говорили — я сужу по другим.")
                conf *= 0.5
                weakest = (0.0, f"про {self.aw._form(c['s'], 'accs')} мне прямо не говорили")
            elif len(c.get("path") or []) > 1 and c["rel"] != "IS_A":
                thoughts.append(f"Исключений среди «{(c.get('path') or [c['s']])[-1]}» я не знаю.")
            confidence = min(confidence, conf)
        thoughts.append(f"Итог: уверена примерно на {int(round(100 * confidence))}%.")
        return {"confidence": confidence, "thoughts": thoughts, "notes": notes,
                "weakest": weakest[1] if weakest else ""}

    @staticmethod
    def amend(reply: str, result: Dict) -> str:
        """Решение после раздумья: сказать как есть, с оговоркой или переспросить."""
        conf = result["confidence"]
        extra = list(result["notes"])
        if conf < 0.4:
            extra.append("Я не уверена" + ("" if result["notes"] else f": {result['weakest']}") + ". Как на самом деле?")
        elif conf < 0.7 and not result["notes"]:
            extra.append(f"Но я не до конца уверена: {result['weakest']}. Поправь, если не так.")
        if not extra:
            return reply
        if re.search(r"^\[[^\]]+\]\s*Да[.:]", reply) and result["notes"]:
            reply = re.sub(r"(^\[[^\]]+\]\s*)Да([.:])", r"\1Скорее да\2", reply, count=1)
        return reply.rstrip() + " " + " ".join(extra)
