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

    # ─── Разбор диалогового ответа ───────────────────────────────
    def think_dialogue(self, user_text: str, reply: str, action) -> Dict:
        """Проверяет не факты, а ход разговора: что от меня ждут и каким путём я ответила.

        Это начальный общий контур. Он фиксирует реальные признаки фразы и
        выбранный механизм, но не изображает проверку смысла там, где её пока нет.
        """
        thoughts: List[str] = []
        u = getattr(self.core, "understanding", None)
        frame = None
        reply_frame = None
        if u is not None:
            try:
                frame = u.sem.parser.parse(user_text)
                reply_frame = u.sem.parser.parse(reply)
            except Exception:
                frame = reply_frame = None

        if frame is None:
            thoughts.append("Не удалось построить смысловую рамку реплики; не буду приписывать ей точное намерение.")
        elif frame.act == "question":
            target = frame.subj.lemma if frame.subj and frame.subj.lemma else ""
            if frame.obj and frame.obj.lemma:
                target = (target + " " + frame.obj.lemma).strip()
            detail = ", ".join(x for x in (frame.wh, frame.wh_role, frame.pred, target) if x)
            thoughts.append("Это вопрос собеседника" + (f" ({detail})" if detail else "") + ". Сначала нужно понять, на какую часть вопроса отвечать.")
        elif frame.act == "command":
            detail = ", ".join(x for x in (frame.pred, frame.xcomp) if x)
            thoughts.append("Это просьба или команда" + (f" ({detail})" if detail else "") + ". Нужно отличить требуемое действие от простого обсуждения.")
        else:
            detail = ", ".join(x for x in (frame.subj.lemma if frame.subj else "", frame.pred) if x)
            thoughts.append("Это сообщение или утверждение" + (f" ({detail})" if detail else "") + ". Не следует автоматически превращать его в вопрос или учебное задание.")

        history = list(getattr(u, "history", []) or []) if u is not None else []
        if history:
            thoughts.append(f"В рабочем контексте есть {len(history)} недавних реплик; их нужно учитывать, если нынешняя фраза зависит от предыдущей.")
        else:
            thoughts.append("В доступной истории Understanding нет предыдущих реплик; неоднозначные ссылки нельзя уверенно разрешать по контексту.")

        mechanism = action.mechanism
        description = MECHANISMS.get(mechanism, ("answer", "неизвестный механизм"))[1]
        thoughts.append(f"Фактически выбранный путь ответа: {description}.")
        if mechanism == "admit":
            thoughts.append("Я не нашла достаточной опоры для ответа; лучше признать пробел, чем выдумывать содержание.")
        elif mechanism in ("ask_unknown", "plan"):
            thoughts.append("Я выбрала уточнение или пошаговое продолжение, а не выдачу неподтверждённого факта.")
        elif mechanism == "social":
            thoughts.append("Я распознала социальный жест; ответ должен учитывать его значение и состояние собеседника.")
        elif action.claims:
            thoughts.append("В ответе есть проверяемые утверждения; для них нужна отдельная проверка происхождения и связей.")
        else:
            thoughts.append("В ответе нет выделенных проверяемых утверждений; фактическую уверенность пока оценить нечем.")

        if not (reply or "").strip():
            thoughts.append("Ответ пустой: ход нельзя считать завершённым.")
        elif reply_frame is not None and reply_frame.act == "question":
            thoughts.append("Моя реплика сама содержит вопрос; это может быть уточнение или приглашение продолжить разговор, а не прямой ответ.")
        else:
            thoughts.append("Сформирована содержательная реплика; её фактическая проверка не подменяет проверку того, насколько она отвечает собеседнику.")

        return {"thoughts": thoughts, "mode": "dialogue_review", "frame": frame,
                "reply_frame": reply_frame, "history_size": len(history)}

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
