"""Разум Эхо — исполнительная часть личности.

Подключается к ядру и проживает каждый ход разговора:

  begin(text)     — начался ход; заводится новое действие
  perceive(text)  — до ответа: это реакция на мой прошлый ответ? (поправка,
                    подтверждение, «не понял», шаг моего плана объяснения)
                    Последствия прошлого действия записываются: меняется
                    надёжность способа, которым я ответила, и настроение.
  note(...)       — механизмы речи и памяти отмечают, что они делали и на что опирались
  finish(reply)   — ответ готов: если в нём есть утверждения, прикинуть последствия
                    (сразу или подумать), при необходимости подумать (внутренний
                    диалог) и поправить ответ; записать действие в журнал
  reflect(frame)  — вопросы о моих действиях: «зачем / почему / как ты это сказала?»,
                    «ты подумала?», «ты уверена?»
  explain(topic)  — просьба объяснить тему: решение и план на несколько сообщений
"""
import re
import time
from typing import Dict, List, Optional

from echo_core.causal_graph import normalize

from mind.actions import INTENTS, MECHANISMS, Action, ActionLog, Step
from mind.consequences import Reliability, decide, percent
from mind.deliberation import Deliberation
from mind.planner import Planner
from mind.discourse import DiscourseRelation
from speech.utterance_plan import build_utterance_plan

TAG_RE = re.compile(r"^\s*\[[^\]]{1,20}\]\s*")


def strip_tag(text: str) -> str:
    return TAG_RE.sub("", text or "").strip()


def put_after_tag(reply: str, prefix: str) -> str:
    m = TAG_RE.match(reply or "")
    return (m.group(0) + prefix + " " + reply[m.end():]) if m else (prefix + " " + (reply or ""))


class Mind:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.log = ActionLog(self.db)
        self.rel = Reliability(self.db)
        self.deliberation = Deliberation(core)
        self.planner = Planner(core)
        self.discourse = DiscourseRelation(core.understanding.sem.parser)
        try:
            from speech.expression_learning import ExpressionLearning
            self.expression_learning = ExpressionLearning(core)
        except Exception as exc:
            self.expression_learning = None
            core.logger.warning(f"[Речь] память речевого опыта не подключена: {exc}")
        self.current: Optional[Action] = None
        self._contradicted = False
        self._hedged = False
        self._response_frame = None
        self.response_plan = None

    # ═════════════ Вспомогательное ═════════════
    @property
    def u(self):
        return getattr(self.core, "understanding", None)

    @property
    def affect(self):
        u = self.u
        return u.affect if u is not None else None

    def _words(self, text: str) -> List[str]:
        return [w.lower() for w in re.findall(r"[А-Яа-яЁёA-Za-z-]+", text or "")]

    def _frame(self, text: str):
        u = self.u
        try:
            return u.sem.parser.parse(text) if u is not None else None
        except Exception:
            return None

    # ═════════════ Ход разговора ═════════════
    def begin(self, text: str):
        # Не позволяем связать действие с эпизодом предыдущего хода.
        self.core._last_episode_id = None
        u = self.u
        self.current = Action(user_text=text.strip(), person=u.user_node if u is not None else "")
        self._contradicted = False
        self._hedged = False
        # Сначала разрешаю доступные ссылки на участников предыдущих реплик.
        resolved_text = text
        if u is not None:
            try:
                resolved_text = u.resolve(text)
            except Exception as e:
                self.core.logger.debug(f"[Разум] разрешение контекста перед планированием: {e}")
        frame = self._frame(resolved_text)
        self._response_frame = frame
        # До запуска обработчиков выбираю не готовую фразу, а тип реакции.
        try:
            plan = self.deliberation.prepare_dialogue(text, frame)
            if resolved_text != text:
                plan["resolved_input"] = resolved_text[:1000]
                plan.setdefault("thoughts", []).append(
                    "Перед выбором реакции восстановила однозначную ссылку на участника "
                    "из недавнего диалога; исходную формулировку сохранила отдельно."
                )
        except Exception as e:
            self.core.logger.debug(f"[Разум] предварительный план диалога: {e}")
            plan = {"phase": "orientation", "strategy": "neutral",
                    "alternatives": ["acknowledge", "ask", "continue"],
                    "reasons": ["Планирование не удалось; безопаснее ответить нейтрально."]}
        # Сравниваю новую формулировку с прежними выражениями той же мысли.
        learner = getattr(self, "expression_learning", None)
        if learner is not None:
            try:
                examples = learner.compare_text(text, limit=6, source="user")
                if examples:
                    plan["expression_comparisons"] = examples
                    plan.setdefault("thoughts", []).append(
                        f"Нашла {len(examples)} прежних выражений той же смысловой структуры; "
                        "сравниваю их грамматическое устройство и происхождение, не копируя фразы."
                    )
            except Exception as e:
                self.core.logger.debug(f"[Речь] сравнение выражений: {e}")
        self.current.decision = dict(plan)
        # Неизменяемый снимок сравнения со знаниями до обучения текущей реплике.
        self.current.decision["turn_response_thought"] = dict(
            plan.get("response_thought") or {}
        )
        self.current.thoughts.extend(plan.get("thoughts", []))
        self.response_plan = plan

    def note(self, mechanism: str, claims: Optional[List[Dict]] = None, detail: str = ""):
        if self.current is None:
            return
        clean = []
        for c in claims or []:
            clean.append({"s": normalize(c["s"]), "rel": c["rel"], "o": normalize(c["o"]),
                          "verdict": c.get("verdict", True), "path": [normalize(x) for x in c.get("path") or []]})
        self.current.steps.append(Step(mechanism, clean, detail))

    def mark(self) -> int:
        return len(self.current.steps) if self.current else 0

    def noted_since(self, mark: int) -> bool:
        return bool(self.current) and len(self.current.steps) > mark

    def prepare_clause_response(self, frame, text: str):
        """Re-plan the response against the exact clause being interpreted.

        begin() plans for the whole user turn. Understanding may split that turn
        into several semantic frames, so reusing the turn-level thought for every
        frame can make the verbalizer answer the wrong proposition.
        """
        try:
            plan = self.deliberation.prepare_dialogue(text, frame)
        except Exception as exc:
            self.core.logger.debug(f"[Разум] план отдельной смысловой части: {exc}")
            return

        # Сохраняю контекст всего хода при перепланировании отдельной
        # смысловой части. Локальный Frame уточняет содержание, но не должен
        # стирать вопрос Эхо, временной контекст или намерение ответа.
        turn_plan = self.response_plan if isinstance(self.response_plan, dict) else {}

        # Сравнение с прежней памятью выполняется в Mind.begin(), до того,
        # как Understanding сохранит текущую реплику. Повторный план строится
        # уже после обучения: его свежий judge() увидел бы собственную запись
        # Эхо как согласие и потерял бы настоящее противоречие. Поэтому для
        # этой смысловой части переношу только исходные результаты сравнения.
        initial_thought = (
            self.current.decision.get("turn_response_thought")
            if self.current is not None and isinstance(self.current.decision, dict)
            else None
        )
        turn_thought = (
            initial_thought
            if isinstance(initial_thought, dict)
            else turn_plan.get("response_thought") or {}
        )
        clause_thought = plan.get("response_thought") or {}
        if isinstance(turn_thought, dict) and isinstance(clause_thought, dict):
            try:
                clause_props = self.u.sem.props(frame) if self.u is not None else []
                clause_keys = {
                    (
                        normalize(getattr(prop, "s", "") or ""),
                        str(getattr(prop, "rel", "") or ""),
                        normalize(getattr(prop, "o", "") or ""),
                        not bool(getattr(prop, "neg", False)),
                    )
                    for prop in (clause_props or [])
                }

                def prior_comparisons(field):
                    return [
                        dict(item)
                        for item in (turn_thought.get(field) or [])
                        if isinstance(item, dict)
                        and (
                            normalize(item.get("subject", "")),
                            str(item.get("relation", "") or ""),
                            normalize(item.get("target", "")),
                            bool(item.get("user_verdict", True)),
                        ) in clause_keys
                    ]

                # Пустой исходный результат тоже важен: он означает, что до
                # обучения старое знание не подтверждало и не опровергало тезис.
                clause_thought["disagreements"] = prior_comparisons("disagreements")
                clause_thought["agreements"] = prior_comparisons("agreements")
                plan["response_thought"] = clause_thought
            except Exception as exc:
                self.core.logger.debug(
                    f"[Разум] перенос исходного сравнения с памятью: {exc}"
                )

        for key in ("previous_echo_text", "response_intent", "time_context",
                    "self_context", "context_relevance"):
            if turn_plan.get(key) and not plan.get(key):
                plan[key] = turn_plan[key]
        turn_link = turn_plan.get("dialogue_link") or {}
        clause_link = plan.get("dialogue_link") or {}
        if (isinstance(turn_link, dict)
                and turn_link.get("kind") not in (None, "", "none")
                and clause_link.get("kind") in (None, "", "none")):
            plan["dialogue_link"] = dict(turn_link)
            if turn_plan.get("response_intent"):
                plan["response_intent"] = dict(turn_plan["response_intent"])

        # Ранний этап Mind.perceive уже мог связать эту реплику
        # с открытым вопросом Эхо. Не теряем эту связь при повторном
        # планировании отдельной смысловой части.
        incoming = (
            (self.current.decision or {}).get("incoming_discourse")
            if self.current is not None else None
        )
        if isinstance(incoming, dict):
            plan["incoming_discourse"] = dict(incoming)
            relation = incoming.get("relation", "")
            plan["dialogue_link"] = {
                "kind": (
                    "possible_answer_to_echo_question"
                    if relation == "possible_answer"
                    else "answer_to_echo_question"
                ),
                "confidence": float(
                    incoming.get("confidence")
                    or (0.35 if relation == "possible_answer" else 0.88)
                ),
                "evidence": list(incoming.get("shared_concepts") or [])[:8]
                    or [relation or "структурная связь с предыдущим вопросом"],
                "answer_polarity": incoming.get("answer_polarity"),
                "question_negated": bool(incoming.get("question_negated", False)),
            }
            link_confidence = float(
                incoming.get("confidence")
                or (0.35 if relation == "possible_answer" else 0.88)
            )
            plan["response_intent"] = {
                "kind": (
                    "tentative_answer_echo_question"
                    if relation == "possible_answer" and link_confidence < 0.6
                    else "answer_echo_question"
                ),
                "confidence": link_confidence,
                "question_text": str(plan.get("previous_echo_text") or "")[:500],
                "evidence": list(incoming.get("shared_concepts") or [])[:8],
            }
        discourse_event = getattr(frame, "discourse_event", None)
        discourse_place = getattr(frame, "discourse_place", None)
        if isinstance(discourse_event, dict):
            plan["discourse_context"] = {
                "kind": "event_reference",
                "text": str(discourse_event.get("text") or "")[:400],
                "predicate": str(discourse_event.get("predicate") or ""),
                "age": max(0, getattr(self.u, "_dialogue_turn", 0) - int(discourse_event.get("turn", 0))),
            }
        if discourse_place is not None:
            plan.setdefault("discourse_context", {})
            plan["discourse_context"]["place"] = str(getattr(discourse_place, "lemma", "") or "")
        self.response_plan = plan
        if self.current is not None:
            self.current.decision.setdefault("clause_response_plans", []).append({
                "text": (text or "")[:500],
                "strategy": plan.get("strategy", "neutral"),
                "response_thought": plan.get("response_thought") or {},
                "dialogue_link": plan.get("dialogue_link") or {},
            })


    def _sync_autobiographical_outcome(self, action: Action) -> None:
        """Propagate later feedback to the episode linked when the action was delivered."""
        episode_id = (action.decision or {}).get("autobiographical_episode_id")
        self_model = getattr(self.core, "self_model", None)
        if episode_id is None or self_model is None:
            return
        try:
            self_model.update_experience_outcome(episode_id, action.outcome)
            if action.outcome in {"confirmed", "corrected"}:
                # Сохраняю только наблюдаемый факт взаимодействия, а не приписываю человеку черту характера по одному эпизоду.
                persons = getattr(self.core, "persons", None)
                person_node = getattr(persons, "current", None) if persons is not None else None
                if person_node:
                    note = (
                        "Собеседник явно подтвердил мой ответ."
                        if action.outcome == "confirmed"
                        else "Собеседник явно исправил мой ответ."
                    )
                    self_model.record_relationship_note(
                        person_node,
                        f"{note} Эпизод: {episode_id}.",
                        source="explicit_feedback",
                        confidence=0.85,
                    )
                claims = action.claims or []
                # Multi-claim feedback does not identify which proposition was assessed.
                if len(claims) == 1:
                    claim = claims[0]
                    subject = claim.get("s")
                    predicate = claim.get("rel")
                    value = claim.get("o")
                    if subject and predicate and value:
                        evidence = str((action.decision or {}).get("feedback_evidence") or "")
                        original = bool(claim.get("verdict", True))
                        accepted = original if action.outcome == "confirmed" else not original
                        self_model.record_epistemic_position(
                            subject, predicate, value, accepted,
                            evidence or f"Собеседник явно {action.outcome} мой вывод.",
                            episode_id=episode_id, confidence=0.85,
                        )
        except Exception as exc:
            self.core.logger.debug(f"[Автобиография] результат действия не обновлён: {exc}")

    def _record_expression_feedback(self, action: Action, kind: str,
                                     evidence: str, confidence: float = 0.9):
        learner = getattr(self, "expression_learning", None)
        if learner is None:
            return
        refs = (action.decision or {}).get("speech_realizations") or {}
        echo_id = refs.get("echo_id")
        if echo_id is None:
            return
        learner.record_feedback(
            echo_id, kind, evidence, "explicit_user_comprehension", confidence
        )

    # ─── До ответа: реакция на моё прошлое действие ─────────────
    def perceive(self, text: str) -> Optional[str]:
        # Если Understanding уже ждёт ответ на собственный вопрос, этот ход
        # должен пройти через его семантический обработчик до ранних реакций Mind.
        # Иначе ранний ответ Mind перехватывает реплику и обучение теряет её.
        if self.u is not None and getattr(self.u, "pending", None):
            return None
        words = self._words(text)
        frame = self._frame(text)

        # Ответ на вопрос о собственном повторяющемся выборе.
        self_model = getattr(self.core, "self_model", None)
        if self_model is not None and self.current is not None:
            try:
                pending_self_question = self_model.pending_self_history_question()
                if pending_self_question and pending_self_question.get("text"):
                    relation = self.discourse.match(
                        pending_self_question["text"], text
                    )
                    if relation is not None and relation.get("relation") != "possible_answer":
                        stored = self_model.record_self_history_reply(
                            pending_self_question.get("question_id"),
                            text,
                            relation,
                        )
                        if stored:
                            self.current.decision = self.current.decision or {}
                            self.current.decision["self_history_user_reply"] = {
                                "question_id": pending_self_question.get("question_id"),
                                "pattern_key": pending_self_question.get("pattern_key"),
                                "relation": dict(relation),
                                "status": "pending_reflection",
                                "truth_assessed": False,
                                "origin": "self_generated_question",
                            }
                            self.current.thoughts.append(
                                "Получила ответ на вопрос о собственном повторяющемся выборе. "
                                "Сохранила его вместе с вопросом и происхождением; "
                                "это свидетельство для сопоставления с моими эпизодами, "
                                "а не обязательная истина."
                            )
            except Exception as exc:
                self.core.logger.debug(
                    f"[Самомодель] ответ на вопрос о собственном опыте не сохранён: {exc}"
                )

        # Отдельно проверяю ответ на вопрос, который Эхо задала сама через инициативу.
        shadow = getattr(self.core, "shadow_learning", None)
        if shadow is not None and self.current is not None:
            try:
                pending_question = shadow.pending_sleep_question()
                if pending_question and pending_question.get("text"):
                    relation = self.discourse.match(pending_question["text"], text)
                    if relation is not None and relation.get("relation") != "possible_answer":
                        stored = shadow.record_sleep_focus_reply(
                            pending_question["focus_key"],
                            pending_question["action_id"],
                            text,
                            relation,
                        )
                        if stored:
                            focus_key = pending_question["focus_key"]
                            action_id = pending_question["action_id"]
                            focus = next(
                                (item for item in shadow.recent_sleep_focus(
                                    limit=500, status=None
                                ) if item.get("focus_key") == focus_key),
                                None,
                            )
                            evidence = (focus or {}).get("evidence") or []
                            analysis = self.discourse.analyze_sleep_answer(
                                pending_question["text"], text, evidence
                            )
                            hypothesis_review = self.discourse.compare_sleep_hypotheses(
                                evidence,
                                user_explanation=text,
                                awareness=getattr(self.core, "awareness", None),
                                focus_subject=(focus or {}).get("subject", ""),
                                focus_relation=(focus or {}).get("relation", ""),
                            )
                            hypothesis_version = shadow.save_sleep_hypothesis_review(
                                focus_key, hypothesis_review
                            )
                            shadow.analyze_sleep_focus_reply(
                                focus_key, action_id, {
                                    **analysis,
                                    "hypothesis_review_version": hypothesis_version,
                                    "hypothesis_review": hypothesis_review,
                                }
                            )
                            self.current.decision = self.current.decision or {}
                            self.current.decision["sleep_focus_user_reply"] = {
                                "focus_key": focus_key,
                                "relation": dict(relation),
                                "analysis": dict(analysis),
                                "hypothesis_review": dict(hypothesis_review),
                                "hypothesis_review_version": hypothesis_version,
                                "status": "analyzed_pending",
                                "origin": "proactive_question",
                            }
                            generalized_models = hypothesis_review.get("generalized_models") or []
                            shared_feature_count = sum(
                                len(item.get("shared_target_features") or [])
                                for item in generalized_models
                            )
                            context_comparison_count = sum(
                                len(item.get("context_comparisons") or [])
                                for item in generalized_models
                            )
                            self.current.thoughts.append(
                                "Сопоставила ответ собеседника с исходными эпизодами. "
                                f"Структурный результат: {analysis.get('status')}; "
                                "это проверка связи, а не оценка истинности ответа. "
                                f"Сформировано вариантов: "
                                f"{len(hypothesis_review.get('hypotheses') or [])}; "
                                f"кандидатов обобщённой модели: {len(generalized_models)}; "
                                f"общих признаковых связей: {shared_feature_count}; "
                                f"сопоставлений контекста: {context_comparison_count}. "
                                "Обобщения остаются гипотезами; частота не считается доказательством."
                            )
                            status = analysis.get("status")
                            subject = str((focus or {}).get("subject") or "эту связь")
                            variants = list(dict.fromkeys(
                                str(item.get("object") or "").strip()
                                for item in evidence
                                if isinstance(item, dict)
                                and str(item.get("object") or "").strip()
                            ))
                            if status == "multiple_contexts":
                                examples = "; ".join(
                                    f"«{item}»" for item in variants[:3]
                                )
                                followup = (
                                    "В моих исходных наблюдениях остаются разные варианты: "
                                    f"{examples}. Какое условие, по-твоему, разделяет эти случаи?"
                                )
                            elif status == "insufficient_link":
                                followup = (
                                    f"Я пока не могу связать твой ответ с исходными наблюдениями "
                                    f"о «{subject}». Можешь привести конкретный пример или "
                                    "объяснить, к какому из этих наблюдений ты относишь ответ?"
                                )
                            elif status == "partial_alignment":
                                concepts = ", ".join(
                                    str(item) for item in (analysis.get("matched_concepts") or [])[:4]
                                )
                                anchor_text = f" «{concepts}»" if concepts else ""
                                followup = (
                                    f"Я нашла в ответе смысловые опоры{anchor_text}, которые "
                                    f"сопоставляются с наблюдениями о «{subject}», но пока не "
                                    "считаю связь доказанной. Какое условие здесь главное?"
                                )
                            else:
                                followup = ""

                            # Если из нескольких эпизодов выделилась устойчивая структура при разных вариантах, спрашиваю о её роли, а не…
                            if status in ("multiple_contexts", "partial_alignment"):
                                structural_pattern = next((
                                    item for item in generalized_models
                                    if item.get("kind") == "inductive_context_pattern"
                                    and item.get("invariant_structure")
                                    and item.get("varying_dimensions")
                                ), None)
                                if structural_pattern:
                                    invariant_values = list(dict.fromkeys(
                                        str(value)
                                        for dimension in structural_pattern.get("invariant_structure", [])
                                        for value in (dimension.get("values") or [])
                                        if str(value).strip()
                                    ))
                                    varying_values = list(dict.fromkeys(
                                        str(value)
                                        for dimension in structural_pattern.get("varying_dimensions", [])
                                        if dimension.get("dimension") == "observed_target"
                                        for value in (dimension.get("values") or [])
                                        if str(value).strip()
                                    ))
                                    if invariant_values and varying_values:
                                        shared_text = ", ".join(
                                            f"«{value}»" for value in invariant_values[:3]
                                        )
                                        variant_text = ", ".join(
                                            f"«{value}»" for value in varying_values[:3]
                                        )
                                        followup = (
                                            "Я заметила повторяющуюся структуру "
                                            f"({shared_text}), хотя наблюдаемые варианты различаются "
                                            f"({variant_text}). Пока это только закономерность "
                                            "в описаниях, а не доказанная причина. "
                                            "Как ты думаешь, общий признак действительно влияет "
                                            "на результат или это совпадение?"
                                        )
                            if followup:
                                shadow.set_sleep_focus_followup(focus_key, followup)
                                self.current.decision["sleep_focus_followup"] = followup
                                return "[ВОПРОС ЭХО] " + followup
                            return None
            except Exception as exc:
                self.core.logger.debug(
                    f"[Диалог] ответ на самостоятельный вопрос сна: {exc}"
                )

        # Сначала проверяю, является ли содержательная реплика ответом на мой предыдущий вопрос.
        previous = self.log.last()
        if previous is not None and previous.outcome == "pending" and previous.reply:
            previous_decision = previous.decision or {}
            curiosity_interest = previous_decision.get("response_curiosity_interest")
            if curiosity_interest is None:
                curiosity_interest = (previous_decision.get("pre_answer") or {}).get(
                    "response_curiosity_interest"
                )
            question_for_match = (
                curiosity_interest.get("question")
                if isinstance(curiosity_interest, dict) and curiosity_interest.get("question")
                else previous.reply
            )
            try:
                relation = self.discourse.match(question_for_match, text)
                if relation is None:
                    from echo_core.echo_core import FEEDBACK_POSITIVE, FEEDBACK_NEGATIVE
                    bare_reply = text.lower().strip().rstrip(".!?… ")
                    if bare_reply in FEEDBACK_POSITIVE:
                        relation = self.discourse.match_polarity(question_for_match, True)
                    elif bare_reply in FEEDBACK_NEGATIVE:
                        relation = self.discourse.match_polarity(question_for_match, False)
            except Exception as exc:
                self.core.logger.debug(f"[Диалог] сопоставление ответа с вопросом: {exc}")
                relation = None
            if relation is not None and self.current is not None:
                # Даже слабая структурная связь полезна для ведения разговора.
                # Возможный ответ остаётся неопределённым и не становится фактом.
                self.current.decision["incoming_discourse"] = dict(relation)
                self.response_plan = self.response_plan or {}
                self.response_plan["incoming_discourse"] = dict(relation)
                self.response_plan["dialogue_link"] = {
                    "kind": (
                        "possible_answer_to_echo_question"
                        if relation.get("relation") == "possible_answer"
                        else "answer_to_echo_question"
                    ),
                    "confidence": float(
                        relation.get("confidence")
                        or (0.35 if relation.get("relation") == "possible_answer" else 0.88)
                    ),
                    "evidence": list(relation.get("shared_concepts") or [])[:8]
                        or [str(relation.get("relation") or "структурная связь")],
                    "answer_polarity": relation.get("answer_polarity"),
                    "question_negated": bool(relation.get("question_negated", False)),
                }
            if relation is not None and relation.get("relation") != "possible_answer":
                # Если предыдущий вопрос возник из размышлений во сне, сохраняю ответ собеседника именно при структурной связи с…
                if curiosity_interest and self.current is not None:
                    curiosity_engine = getattr(self.core, "curiosity_engine", None)
                    if curiosity_engine is not None:
                        try:
                            stored_interest_reply = curiosity_engine.record_interest_reply(
                                curiosity_interest.get("interest_key"), text, relation
                            )
                            if stored_interest_reply:
                                interest_key = curiosity_interest.get("interest_key")
                                reflection = None
                                pending = curiosity_engine.get_interest_for_reflection(interest_key)
                                if pending:
                                    evidence = [
                                        {
                                            "subject": item.get("source", ""),
                                            "relation": item.get("relation", ""),
                                            "object": item.get("target", ""),
                                            "source_text": item.get("source_text", ""),
                                            "observation_id": item.get("observation_id"),
                                        }
                                        for item in pending.get("evidence", [])
                                        if isinstance(item, dict)
                                    ]
                                    structural = self.discourse.analyze_sleep_answer(
                                        pending.get("question", ""), pending.get("reply", ""), evidence
                                    )
                                    hypothesis_review = self.discourse.compare_sleep_hypotheses(
                                        evidence,
                                        user_explanation=pending.get("reply", ""),
                                        awareness=getattr(self.core, "awareness", None),
                                        focus_subject=pending.get("anchor", ""),
                                        focus_relation="",
                                    )
                                    reflection = {
                                        "question": pending.get("question", ""),
                                        "answer_relation": pending.get("relation", {}),
                                        "structural_analysis": structural,
                                        "hypothesis_review": hypothesis_review,
                                        "source_evidence_preserved": True,
                                        "answer_is_verified_truth": False,
                                        "status": "analyzed_pending",
                                    }
                                    curiosity_engine.save_interest_reflection(
                                        interest_key, reflection
                                    )
                                self.current.decision["curiosity_interest_reply"] = {
                                    "interest_key": interest_key,
                                    "relation": dict(relation),
                                    "reflection": reflection,
                                    "status": "analyzed_pending" if reflection else "pending_reflection",
                                }
                                if reflection:
                                    models = (
                                        reflection.get("hypothesis_review", {}).get("generalized_models")
                                        or []
                                    )
                                    self.current.thoughts.append(
                                        "Сопоставила ответ на собственный вопрос с исходными "
                                        "связями и построила предварительное сравнение гипотез. "
                                        f"Структурное соответствие: "
                                        f"{reflection.get('structural_analysis', {}).get('status')}; "
                                        f"кандидатов обобщения: {len(models)}. "
                                        "Ответ не объявлен истиной, исходные наблюдения сохранены."
                                    )
                                else:
                                    self.current.thoughts.append(
                                        "Собеседник ответил на мой самостоятельный вопрос. "
                                        "Ответ сохранён для последующего анализа; он не считается "
                                        "подтверждённым знанием."
                                    )
                        except Exception as exc:
                            self.core.logger.debug(
                                f"[Любознательность] ответ на вопрос не сохранён: {exc}"
                            )
                sleep_focus = previous_decision.get("response_sleep_focus")
                if sleep_focus is None:
                    sleep_focus = (previous_decision.get("pre_answer") or {}).get(
                        "response_sleep_focus"
                    )
                if sleep_focus and self.current is not None:
                    shadow = getattr(self.core, "shadow_learning", None)
                    focus_key = sleep_focus.get("focus_key")
                    if shadow is not None and focus_key:
                        try:
                            stored = shadow.record_sleep_focus_reply(
                                focus_key,
                                (
                                    getattr(self.current, "id", None)
                                    or f"turn:{getattr(self.current, 'ts', time.time())}"
                                ),
                                text,
                                relation,
                            )
                            if stored:
                                self.current.decision = self.current.decision or {}
                                self.current.decision["sleep_focus_user_reply"] = {
                                    "focus_key": focus_key,
                                    "relation": dict(relation),
                                    "status": "pending_reflection",
                                }
                                self.current.thoughts.append(
                                    "Собеседник ответил на мой вопрос, который я вынесла "
                                    "из размышлений во сне. Сохранила ответ рядом с вопросом; "
                                    "его ещё нужно сопоставить со свидетельствами."
                                )
                        except Exception as exc:
                            self.core.logger.debug(
                                f"[Диалог] ответ на вопрос сна не сохранён: {exc}"
                            )
                if self.planner.active:
                    planned = self.planner.react(frame, relation)
                    if planned:
                        reply, what = planned
                        previous.outcome = "answered"
                        previous.decision["discourse_response"] = relation
                        self.log.save(previous)
                        self.note("plan", detail=what)
                        return "[ПОНИМАНИЕ] " + reply
                previous.outcome = "answered"
                previous.decision["discourse_response"] = relation
                self.log.save(previous)
                if self.current is not None:
                    self.current.decision["incoming_discourse"] = dict(relation)
                    self.response_plan = self.response_plan or {}
                    self.response_plan["incoming_discourse"] = dict(relation)
                    self.current.thoughts.append(
                        "Связала реплику с открытым вопросом по смысловым участникам; "
                        "это контекст ответа, а не подтверждение прежних утверждений."
                    )
                return None

        last = self.log.last()
        if last is None or last.outcome != "pending":
            return None
        if frame is not None and frame.act == "question" and frame.subj is not None and frame.subj.kind == "self":
            return None         # «ты уверена? почему ты так ответила?» — это ещё не оценка
        if not last.makes_claims:
            if self._confused(frame) and len(words) <= 4:
                self._record_expression_feedback(last, "misunderstood", text)
                return self._explain_by_steps(last)
            last.outcome = "unresolved"
            self.log.save(last)
            self._sync_autobiographical_outcome(last)
            return None

        # Оценку прошлого ответа принимаю только при сопоставлении содержания новой реплики с конкретными утверждениями Эхо.
        verdict = self._contradiction(text, last)
        if verdict is not None:
            self._contradicted = verdict < 0
        if verdict is None:
            if self._confused(frame) and len(words) <= 4:
                self._record_expression_feedback(last, "misunderstood", text)
                return self._explain_by_steps(last)
            # Отсутствие возражения не является подтверждением.
            last.outcome = "unresolved"
            self.log.save(last)
            self._sync_autobiographical_outcome(last)
            return None

        hedged = last.mode == "deliberate" and last.confidence < 0.7
        self._credit(last, verdict > 0, hedged)
        last.decision.setdefault("feedback_evidence", text[:500])
        last.outcome = "confirmed" if verdict > 0 else "corrected"
        self.log.save(last)
        self._sync_autobiographical_outcome(last)
        a = self.affect
        said = strip_tag(last.reply)[:60]
        if a is not None:
            if verdict > 0:
                a.feel(0.05, f"мой ответ подтвердили: «{said}»")
            else:
                # чем увереннее я была, тем неприятнее ошибка
                a.feel(-(0.04 + 0.08 * max(0.0, min(1.0, last.confidence))), f"меня поправили: «{said}»")

        self._hedged = hedged
        return None

    def _credit(self, last: Action, success: bool, hedged: bool):
        """Кому засчитать результат. Ответ подумав, с оговоркой, оказался неверным — значит,
        подвёл сам способ, а раздумье как раз сработало: оно заметило риск."""
        mech = last.mechanism
        if last.mode == "deliberate":
            if success:
                self.rel.update(mech, "deliberate", True)
                self.rel.update(mech, "fast", True, 0.5)
            elif hedged:
                self.rel.update(mech, "fast", False)
                self.rel.update(mech, "deliberate", True, 0.5)
            else:
                self.rel.update(mech, "deliberate", False)
                self.rel.update(mech, "fast", False)
        else:
            self.rel.update(mech, "fast", success)

    def _confused(self, frame) -> bool:
        """Непонимание: отрицание предиката, чья семантика известна как понимание.

        Здесь нет словаря глаголов. Предикат должен получить смысловую связь
        EXPRESSES из памяти, а сама связь — принадлежать классу понимания.
        Если знания о значении пока нет, реакция остаётся неопределённой.
        """
        if frame is None or not frame.pred or not frame.negation_scopes:
            return False
        sem = getattr(self.u, "sem", None)
        if sem is None:
            return False
        profile = sem.semantic_profile(frame.pred)
        branches = list(profile.get("classifications", {}).values())
        if not branches:
            return False
        # При нескольких известных значениях не выбираю удобное наугад: все доступные смысловые ветви должны подтверждать…
        common_classes = set(branches[0])
        for branch in branches[1:]:
            common_classes.intersection_update(branch)
        if "cognitive_comprehension" not in common_classes:
            return False
        predicate = normalize(frame.pred)
        return any(
            normalize(item.get("lemma") or "") == predicate
            and item.get("scope") in {
                "infinitive_or_predicate", "predicate_or_clause"
            }
            for item in frame.negation_scopes
            if isinstance(item, dict)
        )

    def _contradiction(self, text: str, last: Action) -> Optional[int]:
        """Собеседник сказал то же, что я (+1), или обратное (−1)?"""
        body = text.strip()
        if not body or body.endswith("?"):
            return None
        try:
            facts = self.core.knowledge_extractor.extract_all(body)
        except Exception:
            return None
        aw = self.core.awareness
        for f in facts:
            rel = f.get("relation", "")
            neg = rel.startswith("NOT_")
            base = rel[4:] if neg else rel
            s = self.core._canonical_concept(f.get("subject", ""))
            for c in last.claims:
                if c["rel"] != base or not (c["s"] == s or self.core._same_lemma(c["s"], s)):
                    continue
                if aw._lemma_key(c["o"]) != aw._lemma_key(f.get("object", "")):
                    continue
                return 1 if (not neg) == bool(c["verdict"]) else -1
        return None

    def _explain_by_steps(self, last: Action) -> Optional[str]:
        aw = self.core.awareness
        lines = []
        for c in last.claims[:2]:
            for s, rel, o in self.deliberation.links(c):
                positive = not rel.startswith("NOT_")
                lines.append(aw._say(s, rel if positive else rel[4:], o, positive))
        if not lines:
            return None
        self.note("plan", detail="re-explain")
        cap = lambda x: x[:1].upper() + x[1:]
        if len(lines) == 1:
            return "[ПОНИМАНИЕ] Скажу проще: " + lines[0] + ". Что именно непонятно?"
        steps = " ".join(f"{i}) {cap(x)}." for i, x in enumerate(lines, 1))
        c = last.claims[0]
        end = aw._say(c["s"], c["rel"], c["o"], bool(c["verdict"]))
        return f"[ПОНИМАНИЕ] Объясню по шагам. {steps} Значит, {end}. Какой шаг непонятен?"

    def shape_learning_reply(self, frame, source_text: str, reply: str) -> str:
        """Выражает отдельную смысловую часть один раз.

        Understanding может вызвать вербализатор для каждой части реплики,
        а Mind.finish() завершает уже весь ход. Повторная обработка целого
        хода по плану последней части способна затереть ответы на предыдущие.
        """
        action = self.current
        source = (source_text or "").strip()
        decision = action.decision if action is not None else None
        prior_decision = (
            decision.get("pre_answer", {})
            if isinstance(decision, dict) else {}
        )
        prior_sources = (
            prior_decision.get("verbalized_sources", [])
            if isinstance(prior_decision, dict) else []
        )
        shaped_sources = (
            decision.setdefault("verbalized_sources", list(prior_sources))
            if isinstance(decision, dict) else []
        )

        # Одна и та же часть не должна вербализоваться повторно. Если отдельные
        # части уже обработаны, итоговый вызов finish() не должен подменять
        # собранную реплику планом последней части.
        if source and (
            source in shaped_sources
            or (
                shaped_sources
                and action is not None
                and source == (action.user_text or "").strip()
            )
        ):
            return reply

        result = self._shape_learning_reply(frame, source_text, reply)
        if source and result != reply and isinstance(decision, dict):
            if source not in shaped_sources:
                shaped_sources.append(source[:500])
            decision["verbalized_sources"] = shaped_sources[-12:]
            decision["response_already_verbalized"] = True
        return result

    def _shape_learning_reply(self, frame, source_text: str, reply: str) -> str:
        """Turn a grounded response-thought into words without inventing content.

        The thought candidate is assembled before the answer. Verbalization is
        a separate step and is allowed to use only propositions extracted from
        the current semantic frame.
        """
        plan = getattr(self, "response_plan", None) or {}
        strategy = plan.get("strategy")
        generic_ack = strip_tag(reply).strip().casefold().rstrip(".!?… ")
        is_generic_ack = generic_ack in {"поняла", "понятно"}
        u = self.u
        if strategy not in ("continue", "align", "answer", "acknowledge", "ask"):
            # Выбор стратегии не должен стирать уже распознанный смысл.
            # Если прежний путь оставил только пустое подтверждение, выражаю
            # доступные пропозиции напрямую, не добавляя к ним выводов.
            if is_generic_ack and u is not None and frame is not None:
                try:
                    expressed = []
                    seen = set()
                    for prop in u.sem.props(frame) or []:
                        phrase = u.sem.say(prop).strip().rstrip(".!? ")
                        key = phrase.casefold()
                        if phrase and key not in seen:
                            seen.add(key)
                            expressed.append(phrase)
                        if len(expressed) >= 3:
                            break
                    if expressed:
                        return " ".join(
                            (phrase[:1].upper() + phrase[1:] + ".")
                            for phrase in expressed
                        )
                except Exception as exc:
                    self.core.logger.debug(
                        f"[Речь] выражение пропозиций без стратегии: {exc}"
                    )
            return reply
        thought = plan.get("response_thought") or {}
        utterance_plan = build_utterance_plan(
            thought, strategy,
            dialogue_link=plan.get("dialogue_link") or {},
            response_intent=plan.get("response_intent") or thought.get("response_intent") or {},
        )
        plan["utterance_plan"] = utterance_plan
        if self.current is not None:
            self.current.decision["utterance_plan"] = {
                "version": utterance_plan["version"],
                "unit_kinds": [item["kind"] for item in utterance_plan["units"]],
                "source": utterance_plan["source"],
            }
        dialogue_link = plan.get("dialogue_link") or {}
        linked_answer = dialogue_link.get("kind") in {
            "answer_to_echo_question", "possible_answer_to_echo_question"
        }
        if frame is None or (not thought.get("can_compose") and not linked_answer):
            return reply
        # Если основания расходятся, формирую вопрос из самой структуры
        # расхождения. Не выбираю заранее тему/вопрос и не объявляю расхождение
        # ошибкой: собеседник может указать на разные условия или случаи.
        inquiries = [
            item for item in thought.get("inquiry_candidates", [])
            if isinstance(item, dict)
            and item.get("status") == "unresolved"
            and item.get("kind") == "unresolved_evidence_difference"
        ]
        if inquiries and strategy in ("continue", "ask", "acknowledge"):
            inquiry = inquiries[0]
            current = inquiry.get("current") or {}
            remembered = inquiry.get("remembered") or {}
            try:
                current_text = self.core.awareness._say(
                    inquiry["subject"], inquiry["relation"],
                    current["target"], bool(current.get("polarity", True)),
                )
                remembered_text = self.core.awareness._say(
                    inquiry["subject"], inquiry["relation"],
                    remembered["target"], bool(remembered.get("polarity", True)),
                )
            except Exception:
                current_text = remembered_text = ""
            if current_text and remembered_text:
                if inquiry.get("next_test") == "test_joint_compatibility":
                    question = (
                        "Могут ли оба утверждения быть верны одновременно, "
                        "или они относятся к разным случаям?"
                    )
                elif inquiry.get("next_test") == "compare_scope":
                    question = (
                        "При каких условиях верно каждое из этих утверждений, "
                        "или одно из прежних сведений нужно пересмотреть?"
                    )
                else:
                    question = "Что именно различает эти два свидетельства?"
                response = (
                    "Я сопоставила твою мысль с прежним свидетельством. "
                    f"Сейчас ты говоришь, что {current_text}; в памяти есть сведения, "
                    f"что {remembered_text}. {question}"
                )
                applied = {
                    "applied_strategy": strategy,
                    "response_act": "evidence_difference_question",
                    "response_inquiry": inquiry,
                }
                plan.update(applied)
                if self.current is not None:
                    self.current.decision.update(applied)
                return response
        # Не подменяю согласие автоматическим подтверждением.
        disagreements = [
            item["content"] for item in utterance_plan["units"]
            if item["kind"] == "disagreement"
        ]
        if disagreements:
            item = disagreements[0]
            try:
                statement = self.core.awareness._say(
                    item["subject"], item["relation"], item["target"],
                    bool(item["known_verdict"]),
                )
                if statement:
                    qualifier = (
                        "По моей прежней цепочке рассуждений"
                        if item.get("known_is_inferred")
                        else "У меня есть другое основание"
                    )
                    if self.current is not None:
                        self.current.decision.update({
                            "applied_strategy": strategy,
                            "response_act": "grounded_disagreement",
                            "disagreement": item,
                        })
                    return f"Я не совсем согласна. {qualifier}: {statement}."
            except Exception as exc:
                self.core.logger.debug(f"[Разум] выражение несогласия: {exc}")
        # Совпадение с уже имеющимся знанием — самостоятельная позиция,
        # а не пустое подтверждение и не повтор слов собеседника.
        agreements = [
            item["content"] for item in utterance_plan["units"]
            if item["kind"] == "agreement"
        ]
        if agreements:
            item = agreements[0]
            try:
                statement = self.core.awareness._say(
                    item["subject"], item["relation"], item["target"],
                    bool(item["known_verdict"]),
                )
                if statement:
                    inferred = bool(item.get("known_is_inferred"))
                    applied = {
                        "applied_strategy": strategy,
                        "response_act": "grounded_agreement",
                        "agreement": item,
                    }
                    plan.update(applied)
                    if self.current is not None:
                        self.current.decision.update(applied)
                    if inferred:
                        return (
                            "Моя прежняя цепочка рассуждений приводит к тому же выводу: "
                            f"{statement}."
                        )
                    return f"В моей памяти есть такое же сведение: {statement}."
            except Exception as exc:
                self.core.logger.debug(f"[Разум] выражение обоснованного согласия: {exc}")

        # Новое следствие выражается отдельно от пересказа исходной фразы.
        conclusions = [
            item["content"] for item in utterance_plan["units"]
            if item["kind"] == "inference"
        ]
        if conclusions:
            item = conclusions[0]
            try:
                first = self.core.awareness._say(
                    item["premise"]["subject"], "IS_A",
                    item["premise"]["target"], True,
                )
                second = self.core.awareness._say(
                    item["inherited_fact"]["subject"],
                    item["inherited_fact"]["relation"],
                    item["inherited_fact"]["target"], True,
                )
                conclusion = self.core.awareness._say(
                    item["subject"], item["relation"], item["target"], True,
                )
                if first and second and conclusion:
                    exceptions = [
                        str(value).strip()
                        for value in item.get("exception_evidence", [])
                        if str(value).strip()
                    ]
                    applied = {
                        "applied_strategy": strategy,
                        "response_act": (
                            "grounded_inference_with_scope_check"
                            if exceptions else "grounded_inference_candidate"
                        ),
                        "derived_conclusion": item,
                    }
                    plan.update(applied)
                    if self.current is not None:
                        self.current.decision.update(applied)
                    response = (
                        f"Из того, что {first}, и того, что {second}, "
                        f"получается предварительный вывод: {conclusion}. "
                        "Это вывод по основаниям, а не отдельный подтверждённый факт."
                    )
                    if exceptions:
                        examples = ", ".join(f"«{value}»" for value in exceptions[:3])
                        response += (
                            f" При этом я помню исключения из этой связи: {examples}. "
                            "Не относится ли нынешний случай к такому исключению?"
                        )
                    return response
            except Exception as exc:
                self.core.logger.debug(f"[Разум] выражение нового вывода: {exc}")
        # Если «так» отсылает к недавнему событию, не подменяю им текущую
        # пропозицию. Сначала проверяю, что контекст действительно восстановлен,
        # затем задаю уточнение, позволяющее собеседнику подтвердить или отвергнуть связь.
        event_context = plan.get("discourse_context") or {}
        if ("так" in [w.casefold() for w in self._words(source_text)]
                and event_context.get("kind") == "event_reference"
                and event_context.get("text")
                and strategy in ("continue", "ask", "acknowledge")):
            prior = str(event_context["text"]).strip().rstrip(".!?")
            if prior:
                response = (
                    f"Ты отсылаешь словом «так» к ситуации «{prior}», "
                    "или имеешь в виду другой способ?"
                )
                applied = {
                    "applied_strategy": strategy,
                    "response_act": "clarify_event_reference",
                    "discourse_context": dict(event_context),
                }
                plan.update(applied)
                if self.current is not None:
                    self.current.decision.update(applied)
                return response

        # Стратегия любопытства может породить вопрос и после содержательного ответа пользователя, а не только вместо…
        pre_answer = (
            (self.current.decision or {}).get("pre_answer", {})
            if self.current is not None else {}
        )
        repaired_opening = bool(pre_answer.get("unresolved_reply_repaired"))
        # Не оцениваю готовность ответа по отдельным словам вроде «поняла».
        # Проверяю его смысловую структуру: если ответ уже содержит собственное
        # утверждение, вопрос или просьбу, речевой слой не должен затирать его
        # пересказом пользовательской реплики.
        reply_has_semantic_content = False
        reply_semantics_checked = False
        try:
            reply_frame = u.sem.parser.parse(strip_tag(reply)) if u is not None else None
            if reply_frame is not None:
                reply_has_semantic_content = bool(u.sem.props(reply_frame))
                reply_has_semantic_content = reply_has_semantic_content or (
                    getattr(reply_frame, "act", None) in ("question", "command")
                )
                reply_semantics_checked = True
        except Exception as exc:
            self.core.logger.debug(f"[Речь] проверка готовой реплики: {exc}")
        if (
            (not linked_answer
             and not is_generic_ack and strategy != "ask"
             and not repaired_opening
             and (reply_has_semantic_content or not reply_semantics_checked))
            or u is None
        ):
            return reply
        try:
            props = u.sem.props(frame)
            allowed = {
                (
                    item["subject"],
                    item["relation"],
                    item["target"],
                    bool(item.get("negated", False)),
                )
                for item in (
                    unit["content"] for unit in utterance_plan["units"]
                    if unit["kind"] == "proposition"
                )
            }
            # Сначала собираю смысловые единицы в группы одной грамматической
            # связи. Так «кошка пушистая и ласковая» выражается одной фразой,
            # а не двумя механически склеенными повторами подлежащего.
            grouped = {}
            for prop in props or []:
                subject = normalize(getattr(prop, "s", "") or "")
                relation = str(getattr(prop, "rel", "") or "")
                target = normalize(getattr(prop, "o", "") or "")
                negated = bool(getattr(prop, "neg", False))
                key = (subject, relation, target, negated)
                if key not in allowed:
                    continue
                group_key = (subject, relation, negated)
                group = grouped.setdefault(group_key, {
                    "first": prop, "targets": [], "seen": set()
                })
                if target and target not in group["seen"]:
                    group["seen"].add(target)
                    group["targets"].append(target)

            rendered = []
            list_relations = {
                "LIKES", "NOT_LIKES", "HAS", "IS_A",
                "HAS_PROPERTY", "NOT_HAS_PROPERTY",
                "KNOWS", "WANTS", "FEARS",
            }
            for (subject, relation, negated), group in grouped.items():
                first = group["first"]
                targets = group["targets"]
                try:
                    if len(targets) > 1 and relation in list_relations:
                        original_extra = dict(getattr(first, "extra", {}) or {})
                        original_extra["list"] = targets
                        combined = type(first)(
                            subject, relation, targets[0], negated,
                            getattr(first, "time", None),
                            getattr(first, "word", ""),
                            original_extra,
                        )
                        phrase = u.sem.say(combined).strip()
                    else:
                        phrase = u.sem.say(first).strip()
                except Exception:
                    phrase = ""
                if phrase and phrase not in rendered:
                    rendered.append(phrase)
                if len(rendered) >= 3:
                    break
            if not rendered:
                if linked_answer:
                    answer_text = (source_text or "").strip().rstrip(".!?… ")
                    if answer_text:
                        tentative = (
                            dialogue_link.get("kind")
                            == "possible_answer_to_echo_question"
                            and float(dialogue_link.get("confidence") or 0.0) < 0.6
                        )
                        applied = {
                            "applied_strategy": strategy,
                            "response_act": (
                                "tentatively_acknowledge_answer"
                                if tentative else "acknowledge_answer_to_own_question"
                            ),
                            "response_intent": utterance_plan.get("response_intent") or {},
                        }
                        plan.update(applied)
                        if self.current is not None:
                            self.current.decision.update(applied)
                        incoming = plan.get("incoming_discourse") or {}
                        answer_kind = incoming.get("answer_kind")
                        state_value = ""
                        if answer_kind == "personal_state":
                            # Краткий ответ часто эллиптичен: его смысл находится
                            # в сказуемом или именной части, а не в полной фразе.
                            # Беру только распознанный смысловой носитель.
                            state_value = str(
                                getattr(frame, "pred_word", "")
                                or (
                                    ""
                                    if getattr(frame, "copula", False)
                                    else getattr(frame, "pred", "")
                                )
                                or ""
                            ).strip()
                            state_negated = bool(getattr(frame, "neg", False))
                            if not state_value:
                                properties = getattr(frame, "nominal_properties", []) or []
                                if properties:
                                    state_value = str(properties[0][0] or "").strip()
                                    state_negated = bool(properties[0][1])
                            if not state_value:
                                nominal = getattr(frame, "nominal", None)
                                state_value = str(
                                    getattr(nominal, "lemma", "") or ""
                                ).strip() if nominal is not None else ""
                            if state_value and state_negated:
                                state_value = "не " + state_value

                        if state_value:
                            applied["response_act"] = (
                                "tentatively_paraphrase_personal_state"
                                if tentative else "paraphrase_personal_state"
                            )
                            plan.update(applied)
                            if self.current is not None:
                                self.current.decision.update(applied)
                            if tentative:
                                return (
                                    f"Похоже, ты описываешь своё состояние как "
                                    f"«{state_value}». Я правильно поняла?"
                                )
                            return (
                                f"Поняла: ты описываешь своё состояние как "
                                f"«{state_value}»."
                            )

                        # Если парсер не выделил смысловой носитель, не выдаю
                        # дословный повтор за понимание. Сохраняю связь как
                        # предположение и уточняю только недостающий смысл.
                        applied["response_act"] = "clarify_unrealized_short_answer"
                        plan.update(applied)
                        if self.current is not None:
                            self.current.decision.update(applied)
                        return (
                            "Похоже, ты отвечаешь на мой вопрос о себе, "
                            "но я пока не уловила, что именно ты хотел передать. "
                            "Можешь пояснить?"
                        )
                return reply
            from speech.utterance_plan import realize_dialogue_statement
            statement = realize_dialogue_statement(
                rendered,
                strategy=strategy,
                dialogue_link=plan.get("dialogue_link") or {},
            ).rstrip(".!? ")
            if not statement:
                return reply

            # Ответ на собственный вопрос Эхо — отдельный речевой акт.
            # Сначала принимаю именно полученный ответ; слабую связь обозначаю
            # как предположение и даю возможность поправить меня.
            response_intent = utterance_plan.get("response_intent") or {}
            if response_intent.get("kind") == "answer_echo_question":
                applied = {
                    "applied_strategy": strategy,
                    "response_act": "acknowledge_answer_to_own_question",
                    "response_intent": response_intent,
                }
                plan.update(applied)
                if self.current is not None:
                    self.current.decision.update(applied)
                # Сам факт ответа важнее служебного сообщения о понимании.
                # Выражаю содержание напрямую, не повторяя одну и ту же рамку.
                return statement[:1].upper() + statement[1:] + "."
            if response_intent.get("kind") == "tentative_answer_echo_question":
                applied = {
                    "applied_strategy": strategy,
                    "response_act": "tentatively_acknowledge_answer",
                    "response_intent": response_intent,
                }
                plan.update(applied)
                if self.current is not None:
                    self.current.decision.update(applied)
                # Слабая связь остаётся явно неуверенной, но без длинной
                # мета-фразы. Содержание ответа остаётся главным.
                return "Кажется, " + statement[:1].lower() + statement[1:] + ". Если я связала это не с тем вопросом, поправь меня."

            # Использую найденную память только тогда, когда её участники действительно пересекаются с понятиями текущей реплики.
            if strategy in ("continue", "ask"):
                current_terms = set()
                for item in thought.get("propositions", []):
                    current_terms.update(self._words(item.get("subject", "")))
                    current_terms.update(self._words(item.get("target", "")))
                candidates = []
                for link in thought.get("memory_links", []):
                    kind = link.get("kind")
                    if kind == "curiosity_interest":
                        if link.get("status") != "open" or link.get("is_conclusion"):
                            continue
                        evidence_terms = set(self._words(link.get("anchor", "")))
                        for evidence in link.get("evidence", []):
                            if isinstance(evidence, dict):
                                evidence_terms.update(self._words(evidence.get("source", "")))
                                evidence_terms.update(self._words(evidence.get("target", "")))
                        overlap = current_terms & evidence_terms
                        try:
                            interest_score = float(link.get("interest_score", 0.0))
                        except (TypeError, ValueError):
                            interest_score = 0.0
                        if overlap and interest_score >= 0.62 and link.get("question"):
                            candidates.append((interest_score, len(overlap), 0.0, link))
                        continue
                    if kind == "sleep_focus":
                        if link.get("status") != "open_sleep_question" or link.get("is_conclusion"):
                            continue
                        evidence_terms = set(self._words(link.get("subject", "")))
                        for evidence in link.get("evidence", []):
                            if isinstance(evidence, dict):
                                evidence_terms.update(self._words(evidence.get("object", "")))
                        overlap = current_terms & evidence_terms
                        try:
                            relevance = float(link.get("relevance", 0.0))
                        except (TypeError, ValueError):
                            relevance = 0.0
                        if overlap and relevance >= 0.35:
                            candidates.append((relevance, len(overlap), 0.0, link))
                        continue
                    if kind != "attention_graph_fact":
                        continue
                    if link.get("status") != "retrieved_evidence" or link.get("is_conclusion"):
                        continue
                    evidence_terms = (
                        set(self._words(link.get("subject", "")))
                        | set(self._words(link.get("target", "")))
                    )
                    overlap = current_terms & evidence_terms
                    try:
                        confidence = float(link.get("confidence", 0.0))
                    except (TypeError, ValueError):
                        confidence = 0.0
                    try:
                        relevance = float(link.get("relevance", 0.0))
                    except (TypeError, ValueError):
                        relevance = 0.0
                    if overlap and confidence >= 0.55 and relevance >= 0.35:
                        candidates.append((relevance, len(overlap), confidence, link))
                if candidates:
                    candidates.sort(
                        key=lambda item: (item[0], item[1], item[2]),
                        reverse=True,
                    )
                    selected = candidates[0][3]
                    if selected.get("kind") == "curiosity_interest":
                        curiosity = getattr(self.core, "curiosity_engine", None)
                        if curiosity is not None:
                            curiosity.mark_interest_asked(selected.get("interest_key"))
                        applied = {
                            "applied_strategy": strategy,
                            "response_act": "autonomous_curiosity_question",
                            "response_curiosity_interest": selected,
                        }
                        plan.update(applied)
                        if self.current is not None:
                            self.current.decision.update(applied)
                        return f"{statement[:1].upper() + statement[1:]}. {selected['question']}"
                    if selected.get("kind") == "sleep_focus":
                        evidence = selected.get("evidence") or []
                        examples = list(dict.fromkeys(
                            str(item.get("object") or "").strip()
                            for item in evidence
                            if isinstance(item, dict) and str(item.get("object") or "").strip()
                        ))
                        applied = {
                            "applied_strategy": strategy,
                            "response_act": "resume_sleep_focus",
                            "response_sleep_focus": selected,
                        }
                        plan.update(applied)
                        if self.current is not None:
                            self.current.decision.update(applied)
                        if selected.get("focus_type") == "divergent_evidence":
                            variants = "; ".join(f"«{item}»" for item in examples[:3])
                            if variants:
                                return (
                                    f"{statement[:1].upper() + statement[1:]}. "
                                    "Я раньше оставила открытый вопрос по этой теме: "
                                    f"в разных эпизодах встречались варианты {variants}. "
                                    "Это разные условия или одно из наблюдений требует поправки?"
                                )
                        count = int(selected.get("evidence_count") or 0)
                        return (
                            f"{statement[:1].upper() + statement[1:]}. "
                            f"Во время сна я заметила, что эта связь повторялась в {count} эпизодах. "
                            "Проверим, относится ли она к нынешнему случаю?"
                        )
                    try:
                        related_text = self.core._fact_to_text({
                            "source": selected["subject"],
                            "relation": selected["relation"],
                            "target": selected["target"],
                        }).strip()
                    except Exception:
                        related_text = ""
                    if related_text:
                        applied = {
                            "applied_strategy": strategy,
                            "response_act": "grounded_memory_link_check",
                            "response_memory_link": selected,
                        }
                        plan.update(applied)
                        if self.current is not None:
                            self.current.decision.update(applied)
                        return (
                            f"{statement[:1].upper() + statement[1:]}. "
                            f"В памяти есть связанная запись: {related_text}. "
                            "Она относится к тому же случаю?"
                        )
            applied = {
                "applied_strategy": strategy,
                "response_act": "conversational_grounded_acknowledgement",
                "response_evidence": statement[:400],
                "response_proposition_count": len(rendered),
            }
            plan.update(applied)
            if self.current is not None:
                self.current.decision.update(applied)
            # Без отдельного основания не создаю уточняющий вопрос автоматически.
            if strategy == "continue":
                return statement[:1].upper() + statement[1:] + "."
            if strategy == "ask":
                # Не нашла основания для содержательного вопроса — не подставляю
                # старую заглушку. Оставляю собеседнику осмысленный отклик.
                return statement[:1].upper() + statement[1:] + "."
            # Согласие, отклик и продолжение различаются внутренним речевым актом,
            # но не обязаны каждый раз начинаться с одной и той же служебной фразы.
            return statement[:1].upper() + statement[1:] + "."
        except Exception as exc:
            self.core.logger.debug(f"[Разум] словесное выражение мысли: {exc}")
            return reply

    # ─── Ответ готов: последствия, раздумье, журнал ─────────────
    def finish(self, text: str, reply: str) -> str:
        a = self.current
        if a is None:
            return reply
        if not a.steps:
            a.steps.append(Step(self._guess(reply)))
        if a.makes_claims and a.intent == "answer":
            energy = self.affect.energy if self.affect is not None else 1.0
            d = decide(self.rel, a.mechanism, energy)
            pre_answer = dict(a.decision or {})
            a.decision = {"pre_answer": pre_answer, **d}
            a.mode, a.confidence = d["mode"], d["r_fast"]
            if a.mode == "deliberate":
                t0 = time.time()
                res = self.deliberation.think(a.claims)
                # Preserve pre-answer orientation; factual deliberation adds to it.
                a.thoughts.extend(res["thoughts"])
                a.confidence = res["confidence"]
                reply = self.deliberation.amend(reply, res)
                d["notes"] = bool(res["notes"])
                d["ms"] = int((time.time() - t0) * 1000)
                if self.affect is not None:
                    self.affect.drain(0.02)             # думать — тратить силы
                trace = getattr(self.core, "reasoning_trace", None)
                if trace is not None:
                    trace.extend(f"[Раздумье] {t}" for t in a.thoughts)
            # Ветка фактического ответа тоже может завершиться пустым подтверждением; даём ей тот же шанс выразить…
            try:
                reply = self.shape_learning_reply(
                    self._response_frame or self._frame(text), text, reply
                )
            except Exception as e:
                self.core.logger.debug(f"[Разговор] выражение мысли после вывода: {e}")
        else:
            # Не оставляем без внутреннего разбора социальные, учебные, уточняющие и прочие ответы без формализованных фактов.
            t0 = time.time()
            review = self.deliberation.think_dialogue(text, reply, a)
            # После понимания речевого акта проверяю и сам результат ответа.
            try:
                original_reply = reply
                reply = self.deliberation.repair_unresolved_reply(text, reply, a)
                if reply != original_reply:
                    a.decision["unresolved_reply_repaired"] = True
            except Exception as e:
                self.core.logger.debug(f"[Разговор] проверка ответа: {e}")
            a.thoughts.extend(review["thoughts"])
            a.mode = "dialogue_review"
            pre_answer = dict(a.decision or {})
            a.decision = {"pre_answer": pre_answer,
                          "mode": "dialogue_review",
                          "conversation_mode": review["mode"],
                          "explicit_goal": review["explicit_goal"],
                          "history_size": review["history_size"],
                          "ms": int((time.time() - t0) * 1000)}
            # После фиксации решения выражаем подготовленную мысль: так запись ответа не потеряет выбранный речевой акт или…
            try:
                reply = self.shape_learning_reply(
                    self._response_frame or self._frame(text), text, reply
                )
            except Exception as e:
                self.core.logger.debug(f"[Разговор] итоговое выражение мысли: {e}")
            trace = getattr(self.core, "reasoning_trace", None)
            if trace is not None:
                trace.extend(f"[Разбор диалога] {thought}" for thought in a.thoughts)
        if a.mechanism != "plan" and not any(st.mechanism == "plan" for st in a.steps):
            self.planner.pause()
        if a.mechanism not in ("learning", "fact_lookup", "metamemory", "dialogue", "feedback"):
            self.core._last_statement = None    # «да/нет» дальше будут о моём последнем действии
        if self._contradicted and a.intent == "learn":
            reply = put_after_tag(reply, "Я так и сомневалась — спасибо, что поправил." if self._hedged
                                  else "Ты прав — я ошиблась.")
        a.reply = reply
        try:
            self.log.save(a)
        except Exception as e:
            self.core.logger.error(f"[Разум] журнал: {e}")
        # Сохраняем обе стороны речевого события отдельно: входную формулировку и собственный ответ.
        learner = getattr(self, "expression_learning", None)
        if learner is not None:
            try:
                user_sample = learner.record_text(text, "user", author=a.person, action_id=a.id)
                echo_sample = learner.record_text(strip_tag(reply), "echo", author="Echo", action_id=a.id)
                if user_sample is not None or echo_sample is not None:
                    a.decision.setdefault("speech_realizations", {}).update({
                        "user_id": user_sample, "echo_id": echo_sample
                    })
                    self.log.save(a)
            except Exception as e:
                self.core.logger.debug(f"[Речь] запись речевого опыта: {e}")
        # Привязываем уже принятое и доставленное речевое действие к тому же эпизоду.
        self_model = getattr(self.core, "self_model", None)
        episode_id = getattr(self.core, "_last_episode_id", None)
        if self_model is not None and episode_id is not None:
            try:
                decision = a.decision or {}
                decision_basis = {}
                for key in ("phase", "strategy", "response_act", "applied_strategy",
                            "conversation_mode", "explicit_goal"):
                    value = decision.get(key)
                    if isinstance(value, (str, bool, int, float)):
                        decision_basis[key] = value
                # Keep the evidence that actually influenced this turn.
                for key in ("dialogue_link", "question_focus", "context_relevance"):
                    value = decision.get(key)
                    if value:
                        decision_basis[key] = Deliberation._journal_safe(value)
                temporal_context = decision.get("time_context") or {}
                if temporal_context:
                    decision_basis["time_context"] = Deliberation._journal_safe({
                        "now": temporal_context.get("now", {}),
                        "continuity": temporal_context.get("continuity", {}),
                        "recent_events": temporal_context.get("recent_events", [])[-3:],
                        "recent_occurrences": temporal_context.get("recent_occurrences", [])[-3:],
                        "recent_observations": temporal_context.get("recent_observations", [])[-3:],
                    })
                action_record = {
                    "status": "delivered",
                    "intent": a.intent,
                    "mechanism": a.mechanism,
                    "mode": a.mode,
                    "confidence": max(0.0, min(1.0, float(a.confidence))),
                    "outcome": a.outcome,
                    "steps": [
                        {"mechanism": step.mechanism,
                         "detail": (step.detail or "")[:160],
                         "claim_count": len(step.claims)}
                        for step in a.steps[:8]
                    ],
                    "decision_basis": decision_basis,
                    "delivered_at": time.time(),
                }
                if not self_model.enrich_experience(episode_id, action_record):
                    self.core.logger.debug(
                        f"[Автобиография] эпизод {episode_id} не найден для записи действия"
                    )
                else:
                    a.decision["autobiographical_episode_id"] = str(episode_id)
                    self.log.save(a)
            except Exception as e:
                self.core.logger.debug(f"[Автобиография] решение не привязано к эпизоду: {e}")
        # Перед очисткой текущего Action передаю в независимый контур неизменяемый снимок уже завершённого хода.
        shadow = getattr(self.core, "shadow_learning", None)
        if shadow is not None:
            try:
                shadow.submit_turn({
                    "turn_id": getattr(self.core, "_current_turn_id", None),
                    "created_at": time.time(),
                    "user_text": text,
                    "echo_reply": strip_tag(reply),
                    "initial_thoughts": list(a.thoughts),
                    "action": {
                        "intent": a.intent,
                        "mechanism": a.mechanism,
                        "mode": a.mode,
                        "confidence": a.confidence,
                        "outcome": a.outcome,
                        "decision": dict(a.decision or {}),
                    },
                })
            except Exception as exc:
                self.core.logger.debug(f"[Теневое мышление] снимок хода не передан: {exc}")
        self.core._last_episode_id = None
        self.current = None
        self.response_plan = None
        self._response_frame = None
        return reply

    @staticmethod
    def _guess(reply: str) -> str:
        body = strip_tag(reply).lower()
        if reply.lstrip().startswith("[ПАМЯТЬ]"):
            return "metamemory"
        if body.startswith(("я не нашла", "не знаю", "пока не знаю")):
            return "admit"
        if body.startswith(("я запомнила", "поняла и запомнила", "поняла:", "запомнила")):
            return "learning"
        if body.endswith("?"):
            return "ask_unknown"
        return "core"

    # ═════════════ Вопросы о моих действиях ═════════════
    def reflect(self, f, text: str) -> Optional[str]:
        """Отвечает на вопросы о собственном действии по структуре вопроса.

        Не ищет глагол в словаре «действий»: адресат, временная отнесённость
        и вопросительная роль определяют, относится ли вопрос к прошлому ходу.
        """
        if f is None or f.act != "question" or f.subj is None or f.subj.kind != "self":
            return None

        # Причина, цель и способ прямо запрашивают основание/ход действия.
        asks_reason = f.wh in ("зачем", "почему")
        asks_manner = f.wh == "как" and (f.deictic or f.tense == "past")
        asks_about_past = f.tense == "past" and f.wh_role in ("obj", "pred", "subj")
        asks_about_referent = f.deictic and f.wh_role in ("obj", "pred", "cause", "purpose", "manner")
        if not (asks_reason or asks_manner or asks_about_past or asks_about_referent):
            return None

        last = self.log.last()
        self.note("reflection")
        if last is None:
            return "Я пока ничего не сделала — мы только начали."
        if f.wh == "зачем":
            return self._purpose(last)
        if f.wh == "почему":
            return self._reasons(last)
        if f.wh == "что" or asks_about_past:
            return self._what(last)
        return self._how(last)

    def _you_said(self, last: Action) -> str:
        t = last.user_text.strip()
        verb = "спросил" if t.endswith("?") else "сказал"
        return f"Ты {verb}: «{t}»."

    def _how_text(self, last: Action) -> str:
        aw = self.core.awareness
        parts = []
        for s in last.steps:
            if s.mechanism in ("social",) and len(last.steps) > 1:
                continue
            desc = MECHANISMS.get(s.mechanism, ("", "ответила обычным путём"))[1]
            chain = []
            for c in s.claims[:1]:
                if len(c.get("path") or []) > 1:
                    chain = [aw._say(a, r if not r.startswith("NOT_") else r[4:], o, not r.startswith("NOT_"))
                             for a, r, o in self.deliberation.links(c)]
            if chain:
                desc += ": " + ", ".join(chain)
            if desc not in parts:
                parts.append(desc)
        return "Я " + "; потом ".join(parts) + "." if parts else "Не помню, как я это сделала."

    def _mode_text(self, last: Action) -> str:
        if not last.makes_claims:
            return ""
        d = last.decision or {}
        if last.mode == "deliberate":
            return ("Перед ответом я подумала сама с собой. " + " ".join(last.thoughts)).strip()
        return (f"Ответила сразу, не перепроверяя: этот способ меня обычно не подводит "
                f"(по опыту — примерно {percent(d.get('r_fast', last.confidence))}).")

    def _how(self, last: Action) -> str:
        return " ".join(x for x in (self._how_text(last), self._mode_text(last)) if x)

    def _reasons(self, last: Action) -> str:
        out = [self._you_said(last), self._how_text(last)]
        d = last.decision or {}
        if last.makes_claims and last.mode == "deliberate":
            out.append(f"Этот способ надёжен примерно на {percent(d.get('r_fast', 0.5))}, а если я ошибусь, "
                       f"ты меня поправишь и будешь недоволен. Поэтому я сначала проверила себя. "
                       + (last.thoughts[-1] if last.thoughts else ""))
        elif last.makes_claims:
            out.append(f"Ошибиться было маловероятно (способ надёжен примерно на {percent(d.get('r_fast', 0.8))}), "
                       f"поэтому я не стала тратить время на проверку.")
        if last.outcome == "corrected":
            out.append("Но ты меня поправил — значит, в следующий раз буду осторожнее.")
        return " ".join(x for x in out if x)

    def _purpose(self, last: Action) -> str:
        what, goal = INTENTS.get(last.intent, INTENTS["answer"])
        out = [goal]
        if last.makes_claims and last.mode == "deliberate":
            out.append("А перед ответом проверила себя, чтобы не ошибиться: ошибка тебя бы расстроила.")
        if (last.decision or {}).get("notes") or (last.mode == "deliberate" and last.confidence < 0.7):
            out.append("Оговорку добавила, чтобы ты знал, где я могу ошибаться, и поправил меня, если что.")
        if last.intent == "explain":
            out.append("Смотрю, понял ли ты, и только потом иду дальше.")
        return " ".join(out)

    def _what(self, last: Action) -> str:
        what, _ = INTENTS.get(last.intent, INTENTS["answer"])
        said = strip_tag(last.reply)
        if len(said) > 120:
            said = said[:117].rsplit(" ", 1)[0] + "…"
        return f"Я {what}: «{said}»"

    def _did_think(self, last: Action) -> str:
        if not last.makes_claims:
            return "Тут не над чем было думать: я ничего не утверждала, а " + \
                INTENTS.get(last.intent, INTENTS["answer"])[0] + "."
        if last.mode == "deliberate":
            return "Да. " + " ".join(last.thoughts)
        return "Нет, " + self._mode_text(last)[0].lower() + self._mode_text(last)[1:]

    def _certainty(self, last: Action) -> str:
        if not last.makes_claims:
            return "Тут нечего проверять — я ничего не утверждала."
        if last.mode != "deliberate" or not last.thoughts:
            # спросили «уверена?» — повод подумать сейчас
            res = self.deliberation.think(last.claims)
            last.thoughts, last.confidence, last.mode = res["thoughts"], res["confidence"], "deliberate"
            self.log.save(last)
            head = "Сейчас проверила себя. " + " ".join(res["thoughts"][1:-1])
            notes, weakest = res["notes"], res["weakest"]
        else:
            head, notes, weakest = "Я это обдумала, когда отвечала.", [], ""
        conf = last.confidence
        if conf >= 0.7:
            verdict = f"Да, уверена (примерно на {percent(conf)})."
        elif conf >= 0.4:
            verdict = f"Не до конца (примерно на {percent(conf)})" + (f": {weakest}." if weakest else ".")
        else:
            verdict = f"Нет, не уверена (примерно на {percent(conf)})" + (f": {weakest}." if weakest else ".")
        return " ".join(x for x in [head, verdict] + notes if x)

    # ═════════════ Для панели ═════════════
    SHORT = {"inheritance": "вывод по категориям", "fact_lookup": "прямые факты", "reverse_lookup": "«кто умеет»",
             "causal": "причины", "prediction": "предсказания", "relation": "отношения", "induction": "догадки"}

    def summary(self) -> str:
        parts = []
        last = self.log.last()
        if last is not None:
            what = INTENTS.get(last.intent, INTENTS["answer"])[0]
            if last.makes_claims:
                how = "подумав" if last.mode == "deliberate" else "сразу"
                what += f" ({how}, уверенность {percent(last.confidence)})"
            parts.append("последний ход: " + what)
        rows = self.db.fetchall("SELECT DISTINCT mechanism FROM mind_reliability")
        rel = [f"{self.SHORT.get(m, m)} {percent(self.rel.get(m, 'fast'))}" for (m,) in rows]
        if rel:
            parts.append("надёжность способов: " + ", ".join(rel))
        if self.planner.active and not self.planner.plan.paused:
            p = self.planner.plan
            parts.append(f"объясняю «{p.topic}»: шаг {p.idx + 1} из {len(p.messages)}")
        return "\n".join(parts) or "—"
