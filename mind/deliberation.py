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
import re
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize

# насколько я доверяю знанию в зависимости от того, откуда оно
TRUST = {
    "innate": (0.95, "это я знаю изначально"),
    "confirmed_ai": (0.95, "это подтвердил человек"),
    "statement": (0.9, "мне это говорили"),
    "user": (0.9, "мне это говорили"),
    "correction": (0.9, "меня так поправили"),
    "external": (0.75, "это из внешней базы знаний"),
    "ai_teacher": (0.6, "это рассказал ИИ-учитель, и никто не проверял"),
    "self_formed": (0.55, "это я вывела сама"),
    "induction": (0.55, "это я предположила сама"),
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

    # ─── До ответа: выбор типа реакции ────────────────────────────
    def prepare_dialogue(self, user_text: str, frame=None) -> Dict:
        """До ответа сравнивает типы реакции, не сочиняя несколько готовых реплик."""
        u = getattr(self.core, "understanding", None)
        history = list(getattr(u, "history", []) or []) if u is not None else []
        thoughts = ["Шаг 1. Определяю речевое действие, не приписывая человеку скрытую цель."]
        explicit_goal = bool(frame and frame.act in ("question", "command"))

        if frame is not None and frame.act == "question":
            scores = {"answer": 0.95, "clarify": 0.35, "acknowledge": 0.15, "advise": 0.05}
            evidence = "Есть прямой вопрос: приоритет — ответить по существу."
        elif frame is not None and frame.act == "command":
            scores = {"fulfil": 0.9, "clarify": 0.55, "acknowledge": 0.1, "decline": 0.05}
            evidence = "Есть просьба: сначала проверить ясность и выполнимость."
        elif frame is not None:
            # Обычное утверждение не превращаем автоматически в просьбу о помощи.
            scores = {"acknowledge": 0.7, "continue": 0.6, "ask": 0.25, "advise": 0.1}
            evidence = "Явного вопроса или поручения нет. Сообщение может быть просто обменом мыслями."
        else:
            scores = {"neutral": 0.6, "clarify": 0.3, "ask": 0.2}
            evidence = "Смысловая рамка не построена; выбираю осторожную нейтральную реакцию."

        thoughts.append("Шаг 2. Сопоставляю возможные типы ответа: " +
                        ", ".join(f"{name} ({score:.2f})" for name, score in scores.items()) + ".")
        if history:
            thoughts.append(f"Шаг 3. Учитываю {len(history)} реплик рабочей истории, но не считаю новую тему продолжением старой без связи.")
        else:
            thoughts.append("Шаг 3. Рабочей истории нет; не додумываю контекст.")
        thoughts.append("Основание выбора: " + evidence)
        strategy = max(scores, key=scores.get)
        thoughts.append(f"Шаг 4. Выбираю тип реакции «{strategy}»; остальные варианты пока слабее по имеющимся признакам.")
        thoughts.append("Шаг 5. Теперь смысловой обработчик построит одну формулировку; несколько полных ответов генерировать не нужно.")
        return {"phase": "pre_answer", "strategy": strategy, "alternatives": list(scores),
                "candidate_scores": scores, "explicit_goal": explicit_goal,
                "history_size": len(history), "thoughts": thoughts}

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
