"""Слежение за разговором — то, что делает собеседника живым, а не справочником.

Рабочая память (working_memory.py) держит последние ходы. Здесь — что разум делает с ними:
  * замечает повторы: «Ты уже спрашивал», на третий раз — «Что-то не так?». Ответ не копируется
    слово в слово, как у автомата;
  * помнит свой вопрос: спросила «Почему тебе грустно?», а собеседник ушёл в другую тему —
    через пару ходов вернусь: «Кстати, ты так и не ответил…»;
  * делает выводы по ходу: «это ты, Сёма?» осталось без ответа, но мы говорим уже долго
    и он не возражал — значит, это он.
"""
import re
import time
from typing import Dict, List, Optional

GREETINGS = {"привет", "здравствуй", "здравствуйте", "добрый день", "доброе утро", "добрый вечер", "хай",
             "салют", "приветствую"}
FEEDBACK = {"да", "нет", "ага", "угу", "ладно", "хорошо", "ок", "окей", "спасибо", "понятно", "ясно", "ну",
            "нормально", "конечно", "верно", "не знаю"}
# мои вопросы, которые не ждут ответа по-настоящему (вежливые хвосты и переспросы)
NOT_REAL_QUESTION = re.compile(r"(расскажешь|скажи по-другому|можешь объяснить|поправь|как на самом деле|"
                               r"что ты об этом думаешь|это ты,|— это ты|ты хочешь что-то рассказать|"
                               r"или спросить|подскажешь|научишь|хочешь научить|^какие они|^какой он|^какая она|^какое оно)", re.IGNORECASE)
IDENTITY_PATIENCE = 5       # столько ходов без возражений — и я считаю, что это он


def norm(text: str) -> str:
    t = text.lower().replace("ё", "е")
    t = re.sub(r"[^\w\s-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def split_tag(reply: str):
    if reply.startswith("[") and "]" in reply[:16]:
        tag, body = reply.split("]", 1)
        return tag + "] ", body.strip()
    return "", reply.strip()


class Conversation:
    def __init__(self, core):
        self.core = core
        self.history: List[Dict] = []          # весь разговор этого запуска
        self.open_q: Optional[Dict] = None     # мой вопрос, на который ещё не ответили
        self.guess_turns = 0
        self.guess_noted = False

    # ─── после ответа ───
    def after(self, text: str, reply: str) -> str:
        if not reply or self.core._teaching_by_ai:
            return reply
        n = norm(text)
        is_q = text.strip().endswith("?")
        same = [h for h in self.history if h["norm"] == n] if n and n not in FEEDBACK else []
        repeats = len(same)
        # просьба («расскажи сказку»), на которую я ответила по-новому, — не повтор, а «ещё»
        # ответ стал другим (я узнала новое, устала, рассказала новую сказку) — это не повтор, а новый вопрос
        if same and n not in GREETINGS and split_tag(reply)[1] != split_tag(same[-1]["raw"])[1] \
                and not re.match(r"^(мне|я)\b", n):
            repeats = 0
        raw = reply
        reply = self._repeat(text, n, is_q, repeats, reply)
        reply = self._own_question(text, n, is_q, reply)
        reply = self._identity(text, reply)
        self._age_pending(is_q)
        self.history.append({"norm": n, "text": text, "reply": reply, "raw": raw, "ts": time.time(), "q": is_q})
        if len(self.history) > 200:
            self.history = self.history[-200:]
        return reply

    # ─── повторы ───
    def _repeat(self, text: str, n: str, is_q: bool, repeats: int, reply: str) -> str:
        if repeats <= 0:
            return reply
        tag, body = split_tag(reply)
        nth = repeats + 1
        if n in GREETINGS:
            if repeats == 1:
                return tag + "Мы уже здоровались — привет ещё раз!"
            return tag + f"Ты здороваешься уже {nth}-й раз. Всё хорошо?"
        if is_q:
            if repeats == 1:
                return tag + "Ты уже спрашивал это. " + body
            return tag + f"Ты спрашиваешь это уже {nth}-й раз. Ответ тот же: {self._low(self._first_sentence(body))} " \
                         f"Тебе непонятен мой ответ?"
        m = re.match(r"^мне (\w+)$", n)
        if m and repeats == 1:
            return tag + f"Тебе всё ещё {m.group(1)}… " + body
        if repeats == 1:
            body = re.sub(r"^(Запомнила|Поняла|Хорошо, запомнила)[^.!?]*[.!]\s*", "", body)
            return tag + ("Ты уже говорил это — я помню. " + body).strip()
        return tag + f"Ты говоришь это уже {nth}-й раз — я запомнила с первого. Что-то не так?"

    @staticmethod
    def _low(s: str) -> str:
        return s[:1].lower() + s[1:] if s and not (len(s) > 1 and s[1].isupper()) else s

    @staticmethod
    def _first_sentence(body: str) -> str:
        m = re.match(r"(.+?[.!?])(\s|$)", body)
        return m.group(1) if m else body

    # ─── мой вопрос ───
    def _own_question(self, text: str, n: str, is_q: bool, reply: str) -> str:
        q = self.open_q
        if q is not None:
            if not is_q and n not in GREETINGS and not self._is_request(n):
                self.open_q = None             # ответил (или сказал своё) — вопрос закрыт
            else:
                q["skipped"] += 1
                busy = split_tag(reply)[1].rstrip().endswith("?")     # я и так спрашиваю — не громозжу вопросы
                if q["skipped"] >= 2 and not q.get("reminded") and not busy:
                    q["reminded"] = True
                    self.open_q = None
                    return reply.rstrip() + f" Кстати, ты так и не ответил: {self._low(q['text'])}"
        # новый вопрос, который я задала сама
        tag, body = split_tag(reply)
        sentences = re.findall(r"[^.!?]+[.!?]", body)
        last = sentences[-1].strip() if sentences else ""
        if last.endswith("?") and not NOT_REAL_QUESTION.search(last) and len(last.split()) >= 2 \
                and self.open_q is None:           # первый неотвеченный вопрос важнее новых
            self.open_q = {"text": last, "skipped": 0, "ts": time.time()}
        return reply

    def _is_request(self, n: str) -> bool:
        """«Расскажи сказку», «посчитай» — просьба, а не ответ на мой вопрос."""
        w = n.split()[0] if n else ""
        if not w:
            return False
        try:
            from echo_core.echo_core import _get_morph
            return any(p.tag.mood == "impr" for p in _get_morph().parse(w)[:2])
        except Exception:
            return False

    # ─── «это ты?» без ответа ───
    def _identity(self, text: str, reply: str) -> str:
        u = getattr(self.core, "understanding", None)
        persons = getattr(u, "persons", None) if u is not None else None
        if persons is None or not persons.guess or self.guess_noted:
            return reply
        if re.search(r"\b(нет|не я|я не)\b", text.lower()):
            return reply
        self.guess_turns += 1
        if self.guess_turns < IDENTITY_PATIENCE:
            return reply
        name = persons.confirm_guess()
        self.guess_noted = True
        if u.pending and u.pending.get("kind") == "confirm_person":
            u.pending = None
        if not name:
            return reply
        return reply.rstrip() + f" (Думаю, это всё-таки ты, {name}: мы говорим уже долго, и ты не возражал.)"

    # ─── чужие ожидания стареют ───
    def _age_pending(self, is_q: bool):
        """Я спросила «почему тебе грустно?», а прошло несколько ходов о другом — следующую
        фразу («мяч круглый») уже нельзя принимать за ответ, если в ней нет «потому что»."""
        u = getattr(self.core, "understanding", None)
        p = getattr(u, "pending", None) if u is not None else None
        if not p or p.get("kind") != "state_cause":
            self._seen_pending = None
            return
        if getattr(self, "_seen_pending", None) is p:
            p["skips"] = p.get("skips", 0) + 1
        self._seen_pending = p

    # ─── о чём мы говорили ───
    def themes(self) -> List[str]:
        """Темы этого разговора, которых нет среди предметов: чувства, сказки, счёт, время."""
        out = []
        for h in self.history:
            n = h["norm"]
            m = re.match(r"^мне (\w+)", n)
            if m and f"что тебе было {m.group(1)}" not in out:
                out.append(f"что тебе было {m.group(1)}")
            if re.search(r"сказк", n) and "сказки" not in out:
                out.append("сказки")
            if re.search(r"\bплюс\b|\bминус\b|\bсколько будет\b|\d", n) and "счёт" not in out:
                out.append("счёт")
            if re.search(r"какой сегодня день|какое сегодня число|который час", n) and "какой сегодня день" not in out:
                out.append("какой сегодня день")
        return out
