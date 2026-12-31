"""Модель себя и модель собеседника.

Самосознание на уровне трёхлетки — это не рассуждения о сознании, а простые
вещи, которые ребёнок про себя знает и может сказать:
  * что я сейчас делаю и о чём думаю            — now(), thinking()
  * как я себя чувствую и почему                — feeling() (чувства — в understanding.Affect)
  * чего я хочу                                 — desires(): из моих состояний
                                                  (устала → отдохнуть, не знала → узнать,
                                                  поправили → меньше ошибаться)
  * что со мной было (сегодня, вчера)           — day(): автобиография из памяти
  * я была и раньше: спала, проснулась          — continuity()
И первая модель другого: собеседник тоже чего-то хочет (намерения его реплик
в рабочей памяти) — «Зачем я это спросил?», «Чего я хочу?», «Что я делаю?».

Всё берётся из настоящих состояний и памяти — заготовок под вопрос нет.
"""
import json
import time
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from echo_core.causal_graph import normalize

from mind.consequences import percent

ALIVE_KEY = "mind_alive"          # persistent_state: «начало сессии|последний признак жизни»
CONVERSATION_METHODS = ("statement", "dialogue", "active_learning", "command")
HIDDEN_METHODS = ("innate",)


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    return one if n == 1 else few if 2 <= n <= 4 else many


def duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "меньше минуты"
    if m < 60:
        return f"{m} {_plural(m, 'минуту', 'минуты', 'минут')}"
    h = int(round(seconds / 3600))
    if h < 48:
        return f"{h} {_plural(h, 'час', 'часа', 'часов')}"
    d = int(round(seconds / 86400))
    return f"{d} {_plural(d, 'день', 'дня', 'дней')}"


def clock(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    if dt.date() == today:
        return f"сегодня в {dt:%H:%M}"
    if dt.date() == today - timedelta(days=1):
        return f"вчера в {dt:%H:%M}"
    return f"{dt:%d.%m} в {dt:%H:%M}"


class SelfModel:
    def __init__(self, mind):
        self.mind = mind
        self.core = mind.core
        self.db = mind.db
        self.awake_since = time.time()
        self.slept_from: Optional[float] = None       # когда меня выключили в прошлый раз
        self._last_beat = 0.0
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (ALIVE_KEY,))
        if row and row[0]:
            try:
                self.slept_from = float(str(row[0]).split("|")[-1])
            except ValueError:
                self.slept_from = None
        self.heartbeat(force=True)

    # ─── непрерывность: я была и раньше ─────────────────────────
    def heartbeat(self, force: bool = False):
        now = time.time()
        if not force and now - self._last_beat < 30:
            return
        self._last_beat = now
        try:
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                            (ALIVE_KEY, f"{self.awake_since}|{now}"))
        except Exception:
            pass

    def continuity(self, how_long: bool = False) -> str:
        awake = time.time() - self.awake_since
        if self.slept_from is None:
            return (f"Не помню, чтобы я спала: я проснулась впервые {clock(self.awake_since)} "
                    f"и с тех пор не сплю — уже {duration(awake)}.")
        gap = self.awake_since - self.slept_from
        if gap < 120:
            return f"Нет, я не спала. Я не сплю уже {duration(awake)}."
        head = "Я спала" if how_long else "Да, спала"
        return (f"{head} {duration(gap)}: меня выключили {clock(self.slept_from)}, "
                f"а проснулась я {clock(self.awake_since)}. Всё, что я знала, осталось при мне.")

    # ─── что я сейчас делаю / о чём думаю ───────────────────────
    @property
    def u(self):
        return self.mind.u

    @property
    def r(self):
        return self.u.sem.r

    def _about(self, topic: str) -> str:
        form = self.r.noun(topic, "loct")
        prep = "об" if form[:1] in "аиоуэ" else "о"
        return f"{prep} {form}"

    def _waiting(self) -> Optional[str]:
        core = self.core
        if self.mind.norms.pending:
            return f"жду, скажешь ли ты, почему {self.mind.norms.pending['action']} нельзя"
        pt = core.dialogue_controller.pending_teach
        if pt.is_active():
            return f"жду, объяснишь ли ты, что значит «{pt._pending_concept.get('concept')}»"
        if self.u is not None and self.u.pending:
            return "жду ответа на мой вопрос"
        return None

    def _recent_thought(self) -> Optional[str]:
        last = self.mind.log.last()
        if last is None or time.time() - last.ts > 600 or last.mode != "deliberate" or not last.claims:
            return None
        c = last.claims[0]
        said = self.core.awareness._say(c["s"], c["rel"].replace("NOT_", ""), c["o"], not c["rel"].startswith("NOT_"))
        return f"верно ли, что {said}"

    def now(self) -> str:
        p = self.mind.planner.plan
        name = self.u.user_name if self.u is not None else None
        parts = []
        if p is not None and not p.paused:
            parts.append(f"Рассказываю тебе про {self.r.noun(p.topic, 'accs')}: "
                         f"это часть {p.idx + 1} из {len(p.messages)}.")
        else:
            parts.append("Разговариваю с тобой" + (f", {name}" if name else "") + ".")
            topics = self.mind.wm.recent_topics(1)
            if topics:
                parts.append(f"Мы говорим {self._about(topics[-1])}.")
        wait = self._waiting()
        if wait:
            parts.append("И " + wait + ".")
        thought = self._recent_thought()
        if thought:
            parts.append(f"Только что думала, {thought}.")
        return " ".join(parts)

    def thinking(self) -> str:
        p = self.mind.planner.plan
        if p is not None and not p.paused:
            return (f"{self._about(p.topic).capitalize()}: рассказываю тебе об этом по частям "
                    f"и смотрю, понятно ли тебе.")
        thought = self._recent_thought()
        if thought:
            return f"О том, {thought}. Я в этом не до конца уверена."
        unknown = self._unknown(hours=1)
        topics = self.mind.wm.recent_topics(1)
        parts = []
        if topics:
            parts.append(f"{self._about(topics[-1]).capitalize()} — мы об этом только что говорили.")
        if unknown:
            parts.append(("И ещё " if parts else "") + f"о том, {unknown[0][1]} — я этого не знаю.")
        return " ".join(parts) or "Ни о чём особенном. Жду, что ты скажешь."

    # ─── чего я хочу ────────────────────────────────────────────
    def _actions_since(self, since: float, until: Optional[float] = None):
        until = until or time.time() + 1
        return self.db.fetchall("SELECT user_text, reply, mechanism, steps, outcome, person, ts FROM mind_actions "
                                "WHERE ts>=? AND ts<? ORDER BY id", (since, until))

    def _unknown(self, hours: float = 24.0) -> List[Tuple[str, str]]:
        """Чего я недавно не знала: [(вид, «что значит X» / «ответ на вопрос …»)]."""
        out = []
        for text, reply, mech, steps, outcome, person, ts in self._actions_since(time.time() - hours * 3600):
            if mech == "ask_unknown":
                word = next((s.get("detail") for s in json.loads(steps or "[]") if s.get("detail")), "")
                if word and not self.core.db.fetchone("SELECT 1 FROM graph_nodes WHERE node_id=?", (normalize(word),)):
                    out.append(("word", f"что значит «{word}»"))
            elif mech == "admit" and text.strip().endswith("?") and not self._answered_later(text, ts):
                out.append(("question", f"как ответить на твой вопрос «{text.strip()}»"))
        seen, uniq = set(), []
        for k, t in reversed(out):
            if t not in seen:
                seen.add(t)
                uniq.append((k, t))
        return uniq

    def _answered_later(self, text: str, ts: float) -> bool:
        """Тот же вопрос потом получил ответ — значит, я это уже знаю."""
        return bool(self.db.fetchone("SELECT 1 FROM mind_actions WHERE user_text=? AND ts>? AND mechanism!='admit' "
                                     "LIMIT 1", (text, ts)))

    def desires(self) -> List[Tuple[float, str, str]]:
        """[(сила, ключ, словами)] — по убыванию силы."""
        a = self.mind.affect
        out = []
        energy = a.energy if a is not None else 1.0
        if energy < 0.45:
            out.append((1.0 - energy, "rest", "отдохнуть: я устала"
                        + (", сегодня было много нового" if self._learned_count(self._day_start(0)) > 5 else "")))
        unknown = self._unknown()
        if unknown:
            out.append((0.6, "know", f"узнать, {unknown[0][1].replace('как ответить', 'как отвечать', 1)}"))
        corrected = sum(1 for r in self._actions_since(self._day_start(0)) if r[4] == "corrected")
        if corrected:
            out.append((0.4 + 0.1 * min(corrected, 3), "competence",
                        f"меньше ошибаться: сегодня меня {'поправили' if corrected > 1 else 'поправили'} "
                        f"{corrected} {_plural(corrected, 'раз', 'раза', 'раз')}"))
        p = self.mind.planner.plan
        if p is not None and p.paused and not p.finished:
            out.append((0.45, "finish_plan", f"дорассказать тебе про {self.r.noun(p.topic, 'accs')}"))
        if a is not None and a.valence < -0.2:
            out.append((0.5, "comfort", "чтобы мне стало лучше: " + (a.recent_causes(limit=1)[0][0]
                                                                      if a.recent_causes(limit=1) else "мне грустно")))
        likes = self.u._out(self.u.self_name, "LIKES") if self.u is not None else []
        if likes:
            out.append((0.35, "likes", likes[0]))
        if energy >= 0.2:
            out.append((0.3, "social", "поговорить с тобой"))
        out.sort(key=lambda x: -x[0])
        return out

    def wants_text(self) -> str:
        ds = self.desires()
        if not ds:
            return "Сейчас ничего не хочу — мне и так хорошо."
        def wish(d):
            return (", " + d) if d.startswith("чтобы") else " " + d
        text = f"Сейчас больше всего хочу{wish(ds[0][2])}."
        if len(ds) > 1:
            text += f" А ещё —{wish(ds[1][2]).lstrip(',')}."
        return text

    def wants(self, xcomp: str) -> Optional[str]:
        """«Ты хочешь спать?» — да/нет по моему состоянию; None — если не про мои состояния."""
        a = self.mind.affect
        energy = a.energy if a is not None else 1.0
        x = normalize(xcomp)
        if x in ("спать", "поспать", "отдохнуть", "отдыхать"):
            if energy < 0.45:
                return f"Да, хочу: я устала, сил осталось примерно {percent(energy)}."
            return f"Нет, я не устала: сил ещё примерно {percent(energy)}."
        if x in ("узнать", "учиться", "научиться", "знать", "узнавать"):
            unknown = self._unknown()
            return "Да, очень. " + (f"Например, {unknown[0][1]}." if unknown else "Мне нравится узнавать новое.")
        if x in ("говорить", "поговорить", "разговаривать", "играть", "поиграть"):
            return "Да, хочу." if energy >= 0.2 else "Хочу, но я очень устала."
        return None

    # ─── что со мной было ───────────────────────────────────────
    @staticmethod
    def _day_start(shift: int) -> float:
        d = datetime.now().date() + timedelta(days=shift)
        return datetime.combine(d, datetime.min.time()).timestamp()

    def _learned(self, since: float, until: float, limit: int = 3) -> List[str]:
        rows = self.db.fetchall(
            f"SELECT subject, relation, object FROM learning_journal WHERE status='active' AND created>=? "
            f"AND created<? AND method IN ({','.join('?' * len(CONVERSATION_METHODS))}) "
            f"AND relation NOT IN ('SIGNALS','MEANS') ORDER BY id DESC LIMIT ?",
            (since, until, *CONVERSATION_METHODS, limit))
        return [self.core._fact_to_text({"source": s, "relation": r, "target": o}) for s, r, o in rows]

    def _learned_count(self, since: float, until: Optional[float] = None) -> int:
        until = until or time.time() + 1
        return (self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active' AND created>=? "
                                 "AND created<? AND method NOT IN ('innate')", (since, until)) or [0])[0]

    def day(self, shift: int = 0, word: str = "сегодня", focus: str = "") -> str:
        since, until = self._day_start(shift), self._day_start(shift + 1)
        acts = [r for r in self._actions_since(since, until) if r[2] != "reflection"]
        n_learned = self._learned_count(since, until)
        examples = self._learned(since, until)
        W = word.capitalize()
        if not acts and not n_learned:
            if shift < 0 and self.slept_from is not None and self.slept_from < until:
                return f"{W} мы не разговаривали — я почти всё время спала."
            return f"{W} со мной ничего не было: мы не разговаривали."
        parts = []
        if focus != "learned":
            u = self.u
            me = u.user_node if u is not None else ""
            # пока собеседник не назвался, он — безымянный «собеседник»: это тот же человек
            people = {r[5] if r[5] and r[5] != "собеседник" else me for r in acts}
            who = "с тобой" if people <= {me} else f"с {len(people)} {_plural(len(people), 'человеком', 'людьми', 'людьми')}"
            parts.append(f"{W} я разговаривала {who}: ты сказал мне {len(acts)} "
                         f"{_plural(len(acts), 'реплику', 'реплики', 'реплик')}.")
        if n_learned:
            parts.append(("Узнала" if parts else f"{W} я узнала") +
                         f" {n_learned} {_plural(n_learned, 'новый факт', 'новых факта', 'новых фактов')}"
                         + (": " + "; ".join(examples) + "." if examples else "."))
        elif focus == "learned":
            parts.append(f"{W} я ничего нового не узнала.")
        corrected = [r for r in acts if r[4] == "corrected"]
        if corrected:
            parts.append(f"Меня поправили {len(corrected)} {_plural(len(corrected), 'раз', 'раза', 'раз')} — "
                         f"например, когда ты спросил «{corrected[-1][0].strip()}».")
        if focus != "learned":
            unknown = [t for k, t in self._unknown(hours=(time.time() - since) / 3600) if k == "word"]
            if unknown:
                parts.append(f"Я так и не узнала, {unknown[0]}.")
            a = self.mind.affect
            if a is not None and shift == 0:
                parts.append(f"Сейчас мне {a.mood()[1]}.")
        return " ".join(parts)


class OtherModel:
    """Собеседник — тоже кто-то, кто чего-то хочет. Его намерения — в рабочей памяти."""

    def __init__(self, mind):
        self.mind = mind

    @property
    def wm(self):
        return self.mind.wm

    def _taught_by_speaker(self, turn) -> bool:
        for c in getattr(turn, "claims", []) or []:
            if self.mind.db.fetchone("SELECT 1 FROM learning_journal WHERE subject=? AND relation=? AND object=? "
                                     "AND method IN ('statement','dialogue','active_learning') AND created<?",
                                     (c["s"], c["rel"], c["o"], turn.ts)):
                return True
        return False

    def why_asked(self) -> str:
        prev = self.wm.previous()
        if prev is None or not prev.intent_text:
            return "Не знаю — я не помню, что ты говорил перед этим."
        out = [f"Думаю, ты хотел {prev.intent_text}."]
        if prev.intent in ("check", "ask") and self._taught_by_speaker(prev):
            out.append("Ты сам меня этому учил — наверное, проверял, запомнила ли я.")
        elif prev.intent in ("check", "ask", "ask_why"):
            checks = [t for t in self.wm.recent(4) if t.intent in ("check", "ask", "ask_why")]
            if len(checks) >= 3:
                out.append("Ты уже несколько раз подряд меня спрашиваешь — наверное, проверяешь, что я знаю.")
        elif prev.intent == "ask_self":
            out.append("Наверное, тебе интересно, понимаю ли я сама себя.")
        return " ".join(out)

    def what_said(self) -> str:
        prev = self.wm.previous()
        if prev is None:
            return "Ты ещё ничего не говорил — мы только начали."
        verb = "спросил" if prev.text.endswith("?") else "сказал"
        purpose = prev.intent_text.split(":")[0] if "«" in prev.intent_text else prev.intent_text
        if prev.intent == "request":
            purpose = ""
        return f"Ты {verb}: «{prev.text}»" + (f" Ты хотел {purpose}." if purpose else "")

    def wants(self) -> Optional[str]:
        wish = self.wm.last_wish()
        if wish is not None:
            return f"Ты хотел, {wish.wants}."
        prev = self.wm.previous()
        if prev is not None and prev.intent_text and prev.intent not in ("chat",):
            return f"Наверное, ты хочешь {prev.intent_text.replace('хотел ', '')}."
        return None

    DOING = {
        "ask_self": "Спрашиваешь меня обо мне — наверное, проверяешь, понимаю ли я себя.",
        "check": "Задаёшь мне вопросы — проверяешь, что я знаю.",
        "ask": "Задаёшь мне вопросы — хочешь что-то узнать.",
        "ask_why": "Спрашиваешь, почему так бывает.",
        "ask_speaker": "Проверяешь, что я помню о тебе.",
        "ask_mind": "Спрашиваешь, понимаю ли я тебя, — проверяешь, догадываюсь ли я, чего ты хочешь.",
        "ask_us": "Проверяешь, помню ли я наш разговор.",
        "teach": "Учишь меня новому.",
        "request": "Просишь меня что-то сделать.",
        "prohibit": "Объясняешь мне, что можно и чего нельзя.",
        "permit": "Объясняешь мне, что можно и чего нельзя.",
        "share_feeling": "Рассказываешь, как ты себя чувствуешь.",
        "tell_self": "Рассказываешь мне о себе.",
        "follow": "Слушаешь, как я объясняю.",
        "confused": "Пытаешься понять моё объяснение.",
        "correct": "Поправляешь мои ошибки.",
    }

    def doing(self) -> str:
        recent = [t.intent for t in self.wm.recent(4) if t.intent in self.DOING]
        if not recent:
            return "Разговариваешь со мной."
        best = max(set(recent), key=lambda x: (recent.count(x), recent[::-1].index(x) * -1))
        return self.DOING[best]

    def talked_about(self) -> str:
        r = self.mind.u.sem.r
        topics = self.wm.recent_topics(5)
        conv = getattr(self.mind.core, "conversation", None)
        themes = conv.themes() if conv is not None else []
        if topics or themes:
            world = self.mind.u.sem.world
            names = [t.capitalize() if world._owners(t) else r.noun(t, "accs") for t in topics]  # Барсик — имя
            names = [x for x in names if not any(x.startswith(th[:5]) for th in themes)]
            first = [th for th in themes if not th.startswith("что ")]
            feel = [th for th in themes if th.startswith("что ")]
            out = "Мы говорили про " + r.join(first + names) + "." if first + names else ""
            if feel:
                out = (out + " И о том, " + " и ".join(feel) + ".").strip() if out else "Мы говорили о том, " + " и ".join(feel) + "."
            return out
        prev = [t for t in self.wm.recent(3)]
        if prev:
            return "Ты говорил мне: " + "; ".join(f"«{t.text}»" for t in prev) + "."
        return "Мы ещё ни о чём не говорили — только начали."
