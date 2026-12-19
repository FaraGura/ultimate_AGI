# echo_core/dialogue/pending_teach.py
import re
import time
from typing import Optional

MAX_QUESTION_DEPTH = 3

REFUSAL_REPLIES = {"не знаю", "незнаю", "нет", "не знаю.", "не знаю,", "отстань", "не хочу"}
CONFIRMATION_ONLY_REPLIES = {"да", "да.", "верно", "верно.", "угу", "ага"}


class PendingTeach:
    def __init__(self, knowledge_extractor, core):
        self.knowledge_extractor = knowledge_extractor
        self.core = core
        self._pending_concept: Optional[dict] = None
        self._question_depth: int = 0

    def is_active(self) -> bool:
        return self._pending_concept is not None

    def reset(self):
        """Сброс состояния – вызывается из ExpectationManager при подтверждении/отказе."""
        self._pending_concept = None
        self._question_depth = 0

    def cancel(self):
        """Принудительно сбрасывает ожидание объяснения (без возврата ответа)."""
        self._pending_concept = None
        self._question_depth = 0

    def start_teaching(self, concept: str) -> Optional[str]:
        """
        Запускает ожидание объяснения незнакомого слова. Возвращает
        готовый вопрос-уточнение. concept уже должен быть проверен
        вызывающей стороной как реально неизвестный.
        """
        self._pending_concept = {"concept": concept, "asked_at": time.time()}
        self._question_depth = 1
        return concept  # вопрос формирует curiosity_engine выше по цепочке

    def handle_response(self, user_text: str, act: str) -> Optional[str]:
        if not self._pending_concept:
            return None

        # Вопрос прерывает цепочку обучения — пусть обрабатывается обычным путём
        if act == "QUESTION" or user_text.strip().endswith("?"):
            self._pending_concept = None
            return None

        # Ожидание объяснения — это контекст, а не право перехватывать любую следующую реплику.
        # Принимаем только утверждения, семантически относящиеся к ожидаемому понятию.
        return self._process_teaching(user_text)

    def _matches_concept(self, candidate: str, concept: str) -> bool:
        if not candidate or not concept:
            return False
        left = self.core._canonical_concept(candidate)
        right = self.core._canonical_concept(concept)
        return left == right or self.core._same_lemma(left, right)

    def _process_teaching(self, user_text: str) -> Optional[str]:
        concept = self._pending_concept.get("concept")
        reply_lower = user_text.lower().strip()
        is_refusal = reply_lower in REFUSAL_REPLIES
        is_confirmation_only = reply_lower in CONFIRMATION_ONLY_REPLIES

        if is_refusal:
            self.cancel()
            return "[DUL] Хорошо, не буду настаивать. Расскажешь, когда будешь готов."

        if is_confirmation_only:
            return "[DUL] Я ждала объяснение, а не подтверждение. Можешь описать словами?"

        if not concept:
            return None

        matched = [
            item for item in self.knowledge_extractor.extract_all(user_text)
            if self._matches_concept(item.get("subject", ""), concept)
        ]

        # Допускаем обычную словарную форму «понятие — определение» без слова «это».
        if not matched:
            dash_definition = re.match(
                r"^\s*(.+?)(?:\s*[—–]\s*|\s+-\s+)(.+?)\s*[.!?]?\s*$", user_text
            )
            if dash_definition and self._matches_concept(dash_definition.group(1), concept):
                matched = [{
                    "subject": dash_definition.group(1).strip(),
                    "relation": "IS_A",
                    "object": dash_definition.group(2).strip(),
                }]

        if matched:
            saved = []
            for extracted in matched:
                fact = self.core._learn_fact(extracted["subject"], extracted["relation"],
                                             extracted["object"], method="active_learning")
                if fact:
                    saved.append(fact)
            if saved:
                # Снимаем ожидание только после успешной записи знания.
                self._pending_concept = None
                self.core._last_statement = dict(saved[0])
                text = "; ".join(self.core._fact_to_text(f) for f in saved)
                return self._continue_or_finish(
                    user_text, f"[DUL] Я запомнила: {text}.",
                    taught={concept} | {f["source"] for f in saved}
                )
            # Не теряем контекст обучения: пользователь может дать другое объяснение.
            return f"[DUL] Не получилось сохранить объяснение «{concept}». Попробуй сформулировать иначе."

        # Если говорящий опустил уже известный из вопроса предмет,
        # восстанавливаем его из контекста и грамматической рамки:
        # «Ого это удивление» / «Ого является удивлением».
        # Это структурное разрешение эллипсиса, а не словесный шаблон.
        try:
            understanding = self.core.understanding
            semantics = understanding.sem
            frame = semantics.parser.parse(user_text)
            if frame.act == "statement" and frame.copula:
                subject = semantics.node(frame.subj) if frame.subj is not None else None
                inferred = None
                if frame.nominal is not None and subject is None:
                    nominal = frame.nominal
                    definition = " ".join((nominal.mods or []) + [nominal.lemma or ""]).strip()
                    pos = semantics._parse_lemma(nominal.lemma or "")
                    relation = "HAS_PROPERTY" if pos in ("ADJF", "ADJS", "PRTF", "PRTS") else "IS_A"
                    if definition:
                        inferred = (relation, definition)
                elif (frame.nominal is None and frame.subj is not None
                      and frame.subj.kind == "thing"
                      and (frame.demonstratives or re.search(r"[—–]", user_text))):
                    referent = frame.subj
                    definition = " ".join((referent.mods or []) + [referent.lemma or ""]).strip()
                    if definition:
                        inferred = ("IS_A", definition)

                parsed_props = [
                    prop for prop in semantics.props(frame)
                    if self._matches_concept(prop.s, concept) and prop.rel and prop.o
                ]
                saved = []
                for prop in parsed_props:
                    relation = ("NOT_" + prop.rel) if prop.neg and not prop.rel.startswith("NOT_") else prop.rel
                    fact = self.core._learn_fact(
                        prop.s, relation, prop.o, method="active_learning"
                    )
                    if fact:
                        saved.append(fact)

                if not saved and inferred:
                    relation, definition = inferred
                    fact = self.core._learn_fact(
                        concept, relation, definition, method="active_learning"
                    )
                    if fact:
                        saved.append(fact)

                if saved:
                    self._pending_concept = None
                    self.core._last_statement = dict(saved[0])
                    text = "; ".join(
                        self.core._fact_to_text(fact) or
                        f"«{fact['source']}» — {fact['target']}"
                        for fact in saved
                    )
                    return self._continue_or_finish(
                        user_text,
                        f"[DUL] Я поняла: {text}.",
                        taught={concept} | {fact["source"] for fact in saved}
                    )
        except Exception as e:
            self.core.logger.debug(f"[DUL] Не удалось разобрать контекстное определение: {e}")

        # Короткий указательный ответ «Это растение» не содержит названного
        # предмета. Сохраняем прежний путь для такого отдельного случая.
        try:
            frame = self.core.understanding.sem.parser.parse(user_text)
            if frame.deictic:
                referent = frame.nominal or frame.subj
                definition = referent.lemma if referent is not None else None
                if definition and self.core._capture_object_teaching(concept, definition):
                    self._pending_concept = None
                    return self._continue_or_finish(
                        user_text,
                        f"[DUL] Спасибо, я поняла: «{concept}» — это {definition}.",
                        taught={concept}
                    )
        except Exception as e:
            self.core.logger.debug(f"[DUL] Не удалось связать ответ с ожидаемым понятием: {e}")

        # Не совпало с ожидаемым понятием: не присваиваем реплику уроку.
        # Оставляем ожидание доступным для последующего ответа по теме.
        return None

    def _continue_or_finish(self, user_text: str, base_response: str, taught=None) -> str:
        """Проверяет глубину цепочки уточняющих вопросов и либо продолжает
        (спрашивая про следующее незнакомое слово), либо завершает."""
        if self._question_depth >= MAX_QUESTION_DEPTH:
            self._question_depth = 0
            return base_response

        taught_norm = {str(t).lower() for t in (taught or set())}
        new_unknown = [w for w in self.core._extract_unknown_words(user_text)
                       if w.lower() not in taught_norm
                       and self.core._canonical_concept(w) not in taught_norm]
        if new_unknown:
            next_concept = new_unknown[0]
            self._pending_concept = {"concept": next_concept, "asked_at": time.time()}
            self._question_depth += 1
            return f"{base_response} Но я не знаю, что значит «{next_concept}». Можешь объяснить?"

        self._question_depth = 0
        return base_response