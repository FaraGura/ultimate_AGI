"""Решения и план на несколько ходов вперёд: как донести тему понятно.

Просьба «объясни / расскажи про X» — это цель «чтобы собеседник понял X».
Эхо решает, как её достичь:
  * знаний мало — сказать всё сразу, одним сообщением;
  * знаний много — составить план: что это такое → какие признаки → что умеет →
    где встречается → какие бывают; разбить на сообщения по силам собеседника
    (сколько фактов за раз он усваивает — это выучивается) и вести по плану,
    глядя на реакцию.
Реакции: «понятно / дальше / да» — следующий шаг; «не понял» — тот же шаг
другим способом (сначала проще, потом через сравнение с похожим, потом
спросить, что именно непонятно), и в следующий раз порции будут меньше;
«хватит» — остановиться. Вопрос не по плану — план ждёт, «дальше» его продолжит.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize
from speech.semantics import Prop

STEPS = [
    ("что это такое", ["IS_A"]),
    ("какие признаки", ["HAS_PROPERTY", "NOT_HAS_PROPERTY", "MADE_OF", "PART_OF"]),
    ("что умеет", ["CAN_DO", "NOT_CAN_DO", "USED_FOR"]),
    ("где встречается", ["LOCATED_IN"]),
    ("какие бывают", ["KINDS"]),
]
DEFAULT_CHUNK = 3
MAX_IDLE_TURNS = 6


@dataclass
class Plan:
    topic: str
    messages: List[Tuple[str, List[Tuple[str, str]]]]       # (заголовок шага, [(отношение, объект)])
    idx: int = 0
    attempts: int = 0
    idle: int = 0
    finished: bool = False
    paused: bool = False               # после плана был другой разговор
    history: List[str] = field(default_factory=list)


class Planner:
    def __init__(self, core, lex):
        self.core = core
        self.db = core.db
        self.lex = lex
        self.plan: Optional[Plan] = None
        self.db.execute("""CREATE TABLE IF NOT EXISTS mind_person (
                               node TEXT PRIMARY KEY, chunk INTEGER, understood INTEGER DEFAULT 0,
                               confused INTEGER DEFAULT 0)""")

    # ─── Собеседник: сколько фактов за раз ему удобно ───────────
    @property
    def person(self) -> str:
        u = getattr(self.core, "understanding", None)
        return u.user_node if u is not None else "собеседник"

    def chunk(self) -> int:
        row = self.db.fetchone("SELECT chunk FROM mind_person WHERE node=?", (self.person,))
        return int(row[0]) if row and row[0] else DEFAULT_CHUNK

    def _adjust(self, understood: bool):
        c = self.chunk()
        self.db.execute("INSERT OR IGNORE INTO mind_person (node, chunk) VALUES (?, ?)", (self.person, c))
        if understood:
            self.db.execute("UPDATE mind_person SET understood=understood+1 WHERE node=?", (self.person,))
            row = self.db.fetchone("SELECT understood FROM mind_person WHERE node=?", (self.person,))
            if row and row[0] % 3 == 0 and c < 5:
                self.db.execute("UPDATE mind_person SET chunk=? WHERE node=?", (c + 1, self.person))
        else:
            self.db.execute("UPDATE mind_person SET confused=confused+1, chunk=? WHERE node=?",
                            (max(1, c - 1), self.person))

    # ─── Что я знаю по теме ─────────────────────────────────────
    @property
    def aw(self):
        return self.core.awareness

    @property
    def sem(self):
        return self.core.understanding.sem

    def gather(self, topic: str) -> List[Tuple[str, List[Tuple[str, str]]]]:
        steps = []
        for title, rels in STEPS:
            units: List[Tuple[str, str]] = []
            for rel in rels:
                if rel == "KINDS":
                    items = [normalize(f["source"]) for f in self.aw._in(topic, "IS_A")]
                else:
                    items = [normalize(f["target"]) for f in self.aw._out(topic, rel)]
                for it in dict.fromkeys(items):
                    if it and not self.core._same_lemma(it, topic) and (rel, it) not in units:
                        units.append((rel, it))
            if units:
                steps.append((title, units))
        return steps

    # ─── Как сказать порцию фактов ──────────────────────────────
    def sentence(self, topic: str, rel: str, items: List[str]) -> str:
        r = self.sem.r
        if rel == "KINDS":
            return "Бывают разные: " + r.join(items)
        if rel.replace("NOT_", "") in ("IS_A", "HAS_PROPERTY", "CAN_DO", "LOCATED_IN"):
            return r.cap(self.sem.say(Prop(topic, rel, items[0], extra={"list": items})))
        return "; ".join(self.core._fact_to_text({"source": topic, "relation": rel, "target": x}) for x in items)

    def body(self, topic: str, units: List[Tuple[str, str]], one_by_one: bool = False) -> str:
        groups: Dict[str, List[str]] = {}
        for rel, it in units:
            groups.setdefault(rel, []).append(it)
        out = []
        for rel, items in groups.items():
            if one_by_one:
                out.extend(self.sentence(topic, rel, [x]) for x in items)
            else:
                out.append(self.sentence(topic, rel, items))
        return ". ".join(s.rstrip(".") for s in out if s) + "."

    # ─── Решение и план ─────────────────────────────────────────
    def explain(self, topic: str) -> Optional[str]:
        topic = normalize(topic)
        steps = self.gather(topic)
        total = sum(len(u) for _, u in steps)
        if not total:
            return None
        chunk = self.chunk()
        if total <= chunk:                       # знаний мало — сразу всё, план не нужен
            self.plan = None
            return self.body(topic, [x for _, u in steps for x in u])
        messages = []
        for title, units in steps:
            for i in range(0, len(units), chunk):
                messages.append((title, units[i:i + chunk]))
        self.plan = Plan(topic, messages)
        titles = list(dict.fromkeys(t for t, _ in messages))
        intro = (f"Расскажу про {self.sem.r.noun(topic, 'accs')} по порядку: {', '.join(titles)}. "
                 f"Начну с того, {titles[0]}.")
        return intro + " " + self._deliver()

    def _deliver(self, how: str = "") -> str:
        p = self.plan
        title, units = p.messages[p.idx]
        if how == "simpler":
            text = "Скажу проще. " + self.body(p.topic, units, one_by_one=True)
        elif how == "analogy":
            text = self._analogy(p.topic, units)
        else:
            text = self.body(p.topic, units)
        p.history.append(text)
        if p.idx + 1 < len(p.messages):
            nxt = p.messages[p.idx + 1][0]
            tail = f" Дальше — {nxt}?" if nxt != title else " Продолжить?"
        else:
            tail = f" Это всё, что я знаю про {self.sem.r.noun(p.topic, 'accs')}. Всё понятно?"
            p.finished = True
        return text + tail

    def _analogy(self, topic: str, units: List[Tuple[str, str]]) -> str:
        parents = [normalize(f["target"]) for f in self.aw._out(topic, "IS_A")]
        for parent in parents:
            siblings = [normalize(f["source"]) for f in self.aw._in(parent, "IS_A")
                        if not self.core._same_lemma(f["source"], topic)]
            for sib in siblings:
                shared = [(rel, it) for rel, it in units if rel != "KINDS" and self.aw._has(sib, rel, it)]
                r = self.sem.r
                head = f"Сравню с тем, что похоже. {r.cap(topic)} — это {parent}, как и {sib}."
                if shared:
                    rel, it = shared[0]
                    head += f" Например, {self.aw._say(sib, rel, it, True)} — и {topic} тоже."
                rest = [u for u in units if u not in shared[:1]]
                return head + (" " + self.body(topic, rest, one_by_one=True) if rest else "")
        return "Скажу по-другому, по одному. " + self.body(topic, units, one_by_one=True)

    # ─── Реакция собеседника на шаг плана ───────────────────────
    @property
    def active(self) -> bool:
        return self.plan is not None

    def _frame_terms(self, frame) -> List[str]:
        """Извлекает смысловые опоры из разбора, а не сканирует все слова реплики."""
        if frame is None:
            return []
        terms = []
        for value in (getattr(frame, "pred", ""), getattr(frame, "pred_word", ""),
                      getattr(frame, "xcomp", "")):
            if value:
                terms.extend(str(value).split())
        for ref in (getattr(frame, "subj", None), getattr(frame, "obj", None),
                    getattr(frame, "nominal", None), getattr(frame, "experiencer", None)):
            if ref is not None and getattr(ref, "lemma", ""):
                terms.append(ref.lemma)
        for prop in getattr(frame, "nominal_properties", []) or []:
            if prop and prop[0]:
                terms.append(prop[0])
        for item in getattr(frame, "adjuncts", []) or []:
            ref = item[3] if len(item) > 3 else None
            if ref is not None and getattr(ref, "lemma", ""):
                terms.append(ref.lemma)
        # Для однословных реплик без сказуемого сохраняем морфологические
        # кандидаты: так частица/междометие не теряется только из-за отсутствия
        # обычной предикативной конструкции.
        if not terms and len(getattr(frame, "words", []) or []) <= 3:
            for evidence in getattr(frame, "morphology", []) or []:
                if evidence.get("pos") not in {"PREP", "CONJ"}:
                    lemma = evidence.get("lemma")
                    if lemma:
                        terms.append(lemma)
        return list(dict.fromkeys(terms))

    def _has_frame_category(self, frame, category: str) -> bool:
        return any(self.lex.has(term, category) for term in self._frame_terms(frame))

    def react(self, frame) -> Optional[Tuple[str, str]]:
        """Реагирует на смысловые опоры разобранной реплики в контексте активного плана."""
        p = self.plan
        words = getattr(frame, "words", []) if frame is not None else []
        if p is None or frame is None or not words or len(words) > 7:
            if p is not None:
                p.idle += 1
                if p.idle > MAX_IDLE_TURNS:
                    self.plan = None
            return None

        # Сначала учитываем грамматическую структуру. Отрицание относится
        # к предикату, а не автоматически ко всему набору слов.
        terms = self._frame_terms(frame)
        understood = any(self.lex.has(term, "UNDERSTAND") for term in terms)
        continued = any(self.lex.has(term, "CONTINUE") for term in terms)
        stopped = any(self.lex.has(term, "STOP") for term in terms)
        right = any(self.lex.has(term, "RIGHT") for term in terms)
        wrong = any(self.lex.has(term, "WRONG") for term in terms)
        confused = bool(frame.neg and understood)

        # Короткое отрицательное подтверждение после завершённого объяснения
        # относится к вопросу «всё понятно?», но не всякое «нет» в предложении.
        bare_feedback = (
            len(words) <= 2
            and not getattr(frame, "pred", "")
            and not getattr(frame, "subj", None)
            and not getattr(frame, "obj", None)
        )
        if p.finished and not confused and bare_feedback and wrong and not understood:
            confused = True

        if not (confused or understood or continued or stopped or right or wrong):
            p.idle += 1
            return None

        if p.paused:
            # После другого разговора возвращение требует именно сигнала
            # продолжения; простая оценка прошлого объяснения не возобновляет план.
            if confused or not continued or right:
                return None
            p.paused = False
            p.idle = 0
            if not p.finished:
                p.idx += 1
                if p.idx >= len(p.messages):
                    self.plan = None
                    return None
                return f"Вернусь к рассказу про {self.sem.r.noun(p.topic, 'accs')}. " + self._deliver(), "resumed"
            self.plan = None
            return None

        p.idle = 0
        if confused:
            self._adjust(False)
            p.attempts += 1
            single = len(p.messages[p.idx][1]) == 1
            if p.attempts == 1 and not single:
                return self._deliver_again("simpler"), "not_understood"
            if p.attempts == 1 and single:
                p.attempts = 2
            if p.attempts == 2:
                return self._deliver_again("analogy"), "not_understood"
            return ("Не знаю, как сказать ещё проще. Что именно непонятно — какое слово или какая часть?",
                    "not_understood")

        stop = stopped and not continued and not understood
        if p.finished:
            self.plan = None
            if stop or understood or right:
                self._adjust(True)
                return "Хорошо. Если захочешь, расскажу ещё о чём-нибудь.", "finished"
            return "Хорошо.", "finished"
        if stop:
            self.plan = None
            return "Хорошо, остановлюсь. Если захочешь продолжить — попроси рассказать снова.", "stopped"
        if understood or right or continued:
            self._adjust(True)
        p.idx += 1
        p.attempts = 0
        return self._deliver(), "next"

    def _deliver_again(self, how: str) -> str:
        p = self.plan
        p.finished = False
        p.history.pop() if p.history else None
        return self._deliver(how)

    def pause(self):
        if self.plan is not None:
            self.plan.paused = True
