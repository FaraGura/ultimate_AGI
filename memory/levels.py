# echo_core/memory_levels.py
"""
Уровни памяти Эхо — по образцу памяти человека.

  уровень        аналог у человека                          где лежит у Эхо
  ─────────────  ─────────────────────────────────────────  ─────────────────────────────────
  core           ядро знаний (Spelke), образные схемы       core_schemas.py — правила в коде
                 (Mandler): объект, контакт, опора,          (не меняются разговором)
                 вместилище, шкалы свойств
  base           базовые понятия детства («подкорка»):       learning_journal, method=innate
                 чувства, жесты, простые причины
  semantic       семантическая память (неокортекс):          learning_journal / causal_edges
                 общие знания о видах вещей                  («кошка — животное»)
  language       словарь: что значат слова и жесты           MEANS / ANSWER
  episodic       эпизодическая (гиппокамп): что было,        events (кто, что, с чем, где, когда)
                 когда, с кем
  social         память о людях                              факты о собеседнике
  self           автобиографическая: кто я, что люблю        факты об «эхо», собственные мнения
  procedural     процедурная (базальные ганглии,             procedures (цель → шаги), сила
                 мозжечок): навыки «как делать»              растёт с практикой
  affective      эмоциональная (миндалина): что приятно,     HAS_PROPERTY приятный/неприятный
                 что неприятно                               + состояние Affect
  associative    ассоциации и прайминг                       внешняя база связей (ConceptNet) —
                                                             только подсказки, не факты
  working        рабочая память (префронтальная кора):       Understanding + WorkingMemory,
                 тема, ожидания, последние реплики           живёт только в сессии

Консолидация (во сне): повторяющиеся эпизоды превращаются в общие знания
(«кошка трижды разбивала посуду» → «кошка может разбить посуду»), старые
неважные эпизоды угасают, часто вспоминаемые — крепнут.
"""
import json
import re
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize

LEVELS: Dict[str, Tuple[str, str]] = {
    "core": ("ядро", "врождённые принципы мира: контакт, опора, вместилище, шкалы свойств"),
    "base": ("подкорка", "базовые понятия: чувства, жесты, простые причины"),
    "semantic": ("знания о мире", "общие факты о видах вещей"),
    "language": ("словарь", "что значат слова и жесты"),
    "episodic": ("эпизоды", "что было, когда и с кем"),
    "social": ("люди", "что я знаю о собеседнике"),
    "self": ("я сама", "кто я, что умею, что мне нравится"),
    "procedural": ("навыки", "как что-то делать, по шагам"),
    "affective": ("оценки", "что приятно, а что неприятно"),
    "associative": ("ассоциации", "слабые связи слов — подсказки, не факты"),
    "working": ("рабочая память", "о чём мы говорим прямо сейчас"),
}
USER_NODE = "собеседник"
SELF_NODE = "эхо"

TIME_MARKERS = {
    # Точные относительные дни можно привязать к календарной дате рассказа.
    "позавчера": -2, "вчера": -1, "сегодня": 0, "только что": 0, "сейчас": 0,
    # Времена суток и широкие интервалы не задают конкретный день.
    # Не превращаем их в фиктивные даты для подсчёта независимых событий.
    "утром": None, "вечером": None, "днём": None, "днем": None, "ночью": None,
    "недавно": None, "давно": None, "раньше": None,
    "на прошлой неделе": None, "в прошлом году": None, "завтра": 1,
}
STEP_SPLIT = re.compile(r",\s*(?:а\s+)?(?:потом|затем|после этого|и потом|и затем)\s+|\s+(?:потом|затем|после этого)\s+|,\s*|\s+и\s+")


class MemoryLevels:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.morph = core._get_morph_safe()
        self._ensure()

    # ═════════════ Схема хранения ═════════════
    def _ensure(self):
        cols = [r[1] for r in self.db.fetchall("PRAGMA table_info(learning_journal)")]
        if "level" not in cols:
            self.db.execute("ALTER TABLE learning_journal ADD COLUMN level TEXT")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_journal_level ON learning_journal(level)")
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS events (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   actor TEXT, action TEXT, object TEXT, place TEXT, result TEXT,
                   when_text TEXT, day TEXT, source_text TEXT,
                   about_user INTEGER DEFAULT 0, perspective TEXT DEFAULT 'unknown',
                   strength REAL DEFAULT 1.0, recalled INTEGER DEFAULT 0,
                   consolidated INTEGER DEFAULT 0, created REAL NOT NULL)""")
        event_cols = [r[1] for r in self.db.fetchall("PRAGMA table_info(events)")]
        if "perspective" not in event_cols:
            self.db.execute("ALTER TABLE events ADD COLUMN perspective TEXT DEFAULT 'unknown'")
        if "last_decay_at" not in event_cols:
            self.db.execute("ALTER TABLE events ADD COLUMN last_decay_at REAL")
        # Для старых событий начинаем отсчёт с момента миграции:
        # не применяем задним числом многократное ослабление.
        self.db.execute(
            "UPDATE events SET last_decay_at=? WHERE last_decay_at IS NULL",
            (time.time(),)
        )
        # Earlier versions could mark old personal events as faded (2).
        # Restore them to the retrievable pool; no autobiographical record is
        # discarded merely because it was old or rarely recalled.
        self.db.execute(
            "UPDATE events SET consolidated=0 WHERE about_user=1 AND consolidated=2"
        )
        # Один ход диалога может повторно пройти через обработчик при повторной
        # маршрутизации. ID хода делает такую запись идемпотентной; старые строки
        # остаются без ID и не требуют разрушительной миграции.
        if "source_turn_id" not in event_cols:
            self.db.execute("ALTER TABLE events ADD COLUMN source_turn_id TEXT")
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_source_turn "
            "ON events(source_turn_id) WHERE source_turn_id IS NOT NULL"
        )
        # Отдельно храним каждое сообщение о событии. Строка events пока остаётся
        # отдельной кандидатной записью; совпадение двух рассказов не доказывает,
        # что речь об одном происшествии. candidate_event_id — связь с разбором
        # именно этого упоминания, а не результат дедупликации.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS event_mentions (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   candidate_event_id INTEGER,
                   source_turn_id TEXT,
                   source_text TEXT NOT NULL,
                   reported_at REAL NOT NULL,
                   event_day TEXT,
                   when_text TEXT,
                   actor TEXT, action TEXT, object TEXT, place TEXT, result TEXT,
                   about_user INTEGER DEFAULT 0,
                   perspective TEXT DEFAULT 'unknown',
                   interpretation_confidence REAL,
                   resolution_status TEXT DEFAULT 'unresolved')"""
        )
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_event_mentions_source_turn "
            "ON event_mentions(source_turn_id) WHERE source_turn_id IS NOT NULL"
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_event_mentions_candidate "
            "ON event_mentions(candidate_event_id)"
        )
        # Переносим старые записи событий в журнал упоминаний без удаления
        # и изменения исходных строк. created — историческое время записи.
        self.db.execute(
            """INSERT OR IGNORE INTO event_mentions
               (candidate_event_id, source_turn_id, source_text, reported_at, event_day,
                when_text, actor, action, object, place, result, about_user, perspective,
                interpretation_confidence, resolution_status)
               SELECT e.id, e.source_turn_id, e.source_text, e.created, COALESCE(e.day,''),
                      COALESCE(e.when_text,''), e.actor, e.action, e.object, e.place, e.result,
                      COALESCE(e.about_user,0), COALESCE(e.perspective,'unknown'), NULL, 'unresolved'
               FROM events e
               WHERE e.source_text IS NOT NULL AND e.source_text != ''
                 AND NOT EXISTS (
                     SELECT 1 FROM event_mentions m WHERE m.candidate_event_id=e.id
                 )"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS procedures (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   goal_key TEXT NOT NULL, goal_text TEXT NOT NULL, steps TEXT NOT NULL,
                   source TEXT, uses INTEGER DEFAULT 0, created REAL NOT NULL, updated REAL)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_procedures_goal ON procedures(goal_key)")
        if not self.db.fetchone("SELECT 1 FROM persistent_state WHERE key='levels_v2'"):
            self.retag_all()
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('levels_v2', '1')")

    # ═════════════ Распределение по уровням ═════════════
    def classify(self, subject: str, relation: str, obj: str, method: str = "") -> str:
        s, r, o = normalize(subject), (relation or "").upper(), normalize(obj)
        if method == "innate":
            if r in ("MEANS", "ANSWER", "EXPRESSES", "SIGNALS"):
                return "language"
            if r == "HAS_PROPERTY" and o in ("приятный", "неприятный"):
                return "affective"
            if s == SELF_NODE:
                return "self"
            return "base"
        if s == USER_NODE or s.startswith(USER_NODE + " "):
            return "social"
        if s == SELF_NODE or method == "self_formed":
            return "self"
        if r in ("MEANS", "ANSWER", "EXPRESSES", "SIGNALS"):
            return "language"
        if r.replace("NOT_", "") == "HAS_PROPERTY" and o in ("приятный", "неприятный", "хороший", "плохой"):
            return "affective"
        return "semantic"

    def tag(self, subject: str, relation: str, obj: str, method: str = ""):
        level = self.classify(subject, relation, obj, method)
        self.db.execute(
            "UPDATE learning_journal SET level=? WHERE subject=? AND relation=? AND object=? AND (level IS NULL OR level!=?)",
            (level, normalize(subject), relation, normalize(obj), level))
        return level

    def retag_all(self) -> int:
        rows = self.db.fetchall("SELECT id, subject, relation, object, method FROM learning_journal")
        for rid, s, r, o, m in rows:
            self.db.execute("UPDATE learning_journal SET level=? WHERE id=?", (self.classify(s, r, o, m or ""), rid))
        return len(rows)

    def counts(self) -> Dict[str, int]:
        out = {k: 0 for k in LEVELS}
        for level, n in self.db.fetchall(
                "SELECT COALESCE(level,'semantic'), COUNT(*) FROM learning_journal WHERE status='active' GROUP BY 1"):
            out[level] = out.get(level, 0) + n
        out["episodic"] += (self.db.fetchone("SELECT COUNT(*) FROM events WHERE consolidated=0") or [0])[0]
        out["procedural"] = (self.db.fetchone("SELECT COUNT(*) FROM procedures") or [0])[0]
        try:
            from memory.core_schemas import SCALES, ACTIONS, ABDUCTION, PRINCIPLES
            out["core"] = len(SCALES) + len(ACTIONS) + len(ABDUCTION) + len(PRINCIPLES)
        except Exception:
            pass
        try:
            out["associative"] = (self.db.fetchone(
                "SELECT COUNT(*) FROM graph_edges WHERE provenance LIKE '%external_db%'") or [0])[0]
        except Exception:
            pass
        return out

    def describe(self) -> str:
        c = self.counts()
        u = getattr(self.core, "understanding", None)
        topic = u.topic if u else None
        lines = []
        for key in ("core", "base", "semantic", "language", "episodic", "social", "self", "procedural",
                    "affective", "associative"):
            name, what = LEVELS[key]
            lines.append(f"{name} — {what} ({c.get(key, 0)})")
        wm = f"рабочая память — сейчас мы говорим про «{topic}»" if topic else "рабочая память — сейчас пуста"
        return ("Моя память устроена слоями, как у человека: " + "; ".join(lines) + f"; {wm}. "
                "Ядро и подкорка — фундамент, на нём строятся знания; эпизоды во сне превращаются в знания, "
                "а навыки крепнут, когда я ими пользуюсь.")

    # ═════════════ Морфология ═════════════
    def _parse(self, w):
        return self.morph.parse(w)[0] if self.morph else None

    def _lemma(self, w: str) -> str:
        p = self._parse(w)
        return p.normal_form if p else w

    def _when(self, text: str) -> Tuple[Optional[str], str]:
        low = text.lower()
        for marker in sorted(TIME_MARKERS, key=len, reverse=True):
            if re.search(r"\b" + marker + r"\b", low):
                shift = TIME_MARKERS[marker]
                day = (datetime.now() + timedelta(days=shift)).date().isoformat() if shift is not None else ""
                return marker, day
        # Неизвестная дата события не равна дате, когда о нём рассказали.
        return None, ""

    # ═════════════ Эпизоды: события ═════════════
    def parse_event(self, text: str) -> Optional[Dict]:
        """«Вчера моя кошка разбила чашку на кухне» → событие. Признак эпизода — конкретное
        событие: глагол в прошедшем времени или метка времени («вчера», «утром», «сейчас»)."""
        if not self.morph or "?" in text:
            return None
        low = text.lower().strip(" .!")
        words = re.findall(r"[а-яё]+", low)
        if len(words) < 2 or len(words) > 14:
            return None
        when, day = self._when(low)
        verb_i, verb = None, None
        for i, w in enumerate(words):
            p = self._parse(w)
            if p and p.tag.POS == "VERB":
                verb_i, verb = i, p
                break
        if verb is None:
            return None
        past = "past" in verb.tag
        # Будущее и условные сценарии — не произошедшие события.
        # Для них позже нужен отдельный слой планов/прогнозов.
        if "futr" in verb.tag:
            return None
        if not past and not when:
            return None          # «кошка ловит мышей» — общее знание, не эпизод
        if verb.normal_form in ("быть", "являться", "называться", "звать", "мочь", "уметь"):
            return None
        first_person = "1per" in verb.tag or words[0] in ("я", "мы")
        actor, obj, place = None, None, None
        poss = ""
        for i, w in enumerate(words):
            p = self._parse(w)
            if not p:
                continue
            if w in ("мой", "моя", "моё", "мои", "наш", "наша"):
                poss = "твоя " if p.tag.gender == "femn" else "твой " if p.tag.gender == "masc" else "твоё "
                continue
            if p.tag.POS == "NOUN":
                prev = words[i - 1] if i else ""
                if prev in ("в", "на", "во", "у", "под", "около", "возле", "за"):
                    place = place or f"{prev} {w}"
                elif i < verb_i and not actor and p.tag.case == "nomn":
                    actor = (poss + p.normal_form) if poss else p.normal_form
                    poss = ""
                elif i > verb_i and not obj and p.tag.case in ("accs", "gent", "nomn"):
                    obj = p.normal_form
        if words[0] == "я" or "1per" in verb.tag or ("я" in words[:verb_i] and not actor) or \
                ("мы" in words[:verb_i] and not actor):
            actor = "ты" if "мы" not in words[:verb_i] else "вы"
        if not actor:
            for i, w in enumerate(words[verb_i + 1:], verb_i + 1):
                p = self._parse(w)
                if p and p.tag.POS == "NOUN" and p.tag.case == "nomn" and p.normal_form != obj:
                    actor = p.normal_form
                    break
        if not actor and not obj:
            return None
        result = None
        try:
            from memory.core_schemas import TARGETS
            result = TARGETS.get(verb.normal_form)
        except Exception:
            pass
        associated_actor = bool(actor and actor.startswith(("твой ", "твоя ", "твоё ", "твои ", "ваш ", "ваша ")))
        perspective = "first_person" if first_person else "associated" if associated_actor else "third_person" if actor else "unknown"
        about_user = first_person or associated_actor
        return {"actor": actor, "action": verb.normal_form, "action_word": words[verb_i], "object": obj,
                "place": place, "result": result, "when_text": when or "", "day": day,
                "about_user": int(about_user), "perspective": perspective, "text": text.strip()}

    def remember_event(self, ev: Dict) -> int:
        """Сохраняет кандидат события и отдельное упоминание о нём.

        Повторная обработка одного хода идемпотентна. Новый рассказ в другом
        ходе создаёт новое упоминание; связывать рассказы в одно происшествие
        будет отдельный механизм идентификации событий.
        """
        turn_id = getattr(self.core, "_current_turn_id", None)
        values = (ev["actor"], ev["action"], ev["object"], ev["place"], ev["result"], ev["when_text"], ev["day"],
                  ev["text"], ev["about_user"], ev.get("perspective", "unknown"), time.time())
        if turn_id:
            self.db.execute(
                "INSERT OR IGNORE INTO events "
                "(actor, action, object, place, result, when_text, day, source_text, about_user, perspective, created, source_turn_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                values + (turn_id,))
            row = self.db.fetchone("SELECT id FROM events WHERE source_turn_id=?", (turn_id,))
            if row:
                event_id = int(row[0])
            else:
                cur = self.db.execute(
                    "INSERT INTO events (actor, action, object, place, result, when_text, day, source_text, about_user, perspective, created) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)", values)
                event_id = int(cur.lastrowid)
        else:
            cur = self.db.execute(
                "INSERT INTO events (actor, action, object, place, result, when_text, day, source_text, about_user, perspective, created) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)", values)
            event_id = int(cur.lastrowid)

        # Неизвестная интерпретация не отбрасывается: сохраняем исходный текст,
        # время рассказа и извлечённые поля отдельно от времени самого события.
        mention_values = (
            event_id, turn_id, ev["text"], time.time(), ev.get("day") or "",
            ev.get("when_text") or "", ev.get("actor"), ev.get("action"),
            ev.get("object"), ev.get("place"), ev.get("result"),
            int(ev.get("about_user", 0)), ev.get("perspective", "unknown"), None, "unresolved"
        )
        if turn_id:
            self.db.execute(
                "INSERT OR IGNORE INTO event_mentions "
                "(candidate_event_id, source_turn_id, source_text, reported_at, event_day, when_text, "
                "actor, action, object, place, result, about_user, perspective, interpretation_confidence, resolution_status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                mention_values
            )
        else:
            self.db.execute(
                "INSERT INTO event_mentions "
                "(candidate_event_id, source_turn_id, source_text, reported_at, event_day, when_text, "
                "actor, action, object, place, result, about_user, perspective, interpretation_confidence, resolution_status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                mention_values
            )
        return event_id

    def recall_events(self, about: Optional[str] = None, day: Optional[str] = None, limit: int = 5) -> List[Dict]:
        q = "SELECT id, actor, action, object, place, result, when_text, day, source_text, perspective, created FROM events WHERE 1=1"
        args: list = []
        if about:
            a = normalize(about)
            q += " AND (actor LIKE ? OR object=? OR place LIKE ?)"
            args += [f"%{a}", a, f"%{a}%"]
        if day:
            q += " AND day=?"
            args.append(day)
        q += " ORDER BY created DESC LIMIT ?"
        args.append(limit)
        rows = self.db.fetchall(q, tuple(args))
        out = []
        for r in rows:
            out.append(dict(zip(("id", "actor", "action", "object", "place", "result", "when_text", "day",
                                 "text", "perspective", "created"), r)))
            self.db.execute("UPDATE events SET recalled=recalled+1, strength=MIN(1.5, strength+0.1) WHERE id=?", (r[0],))
        return out

    # ═════════════ Навыки: как делать ═════════════
    _PROC_RE = re.compile(r"^\s*(?:чтобы|что бы)\s+(.+?),?\s+(?:нужно|надо|следует|необходимо|нужно сначала|надо сначала)\s+(.+?)\s*$")
    _PROC_RE2 = re.compile(r"^\s*как\s+(.+?)\s*:\s*(.+?)\s*$")

    def goal_key(self, phrase: str) -> str:
        words = []
        for w in re.findall(r"[а-яё]+", phrase.lower()):
            p = self._parse(w)
            if p and p.tag.POS in ("INFN", "VERB", "NOUN", "ADJF"):
                words.append(p.normal_form)
        return " ".join(words)

    def parse_procedure(self, text: str) -> Optional[Tuple[str, List[str]]]:
        low = text.strip().rstrip(".!").lower()
        m = self._PROC_RE.match(low) or self._PROC_RE2.match(low)
        if not m:
            return None
        goal = m.group(1).strip()
        body = re.sub(r"^\s*сначала\s+", "", m.group(2))
        steps = [s.strip(" .") for s in STEP_SPLIT.split(body) if s and s.strip(" .")]
        steps = [re.sub(r"^(сначала|потом|затем|и)\s+", "", s) for s in steps]
        if not goal or not steps:
            return None
        return goal, steps

    def learn_procedure(self, goal: str, steps: List[str], source: str = "user") -> bool:
        key = self.goal_key(goal)
        if not key:
            return False
        now = time.time()
        row = self.db.fetchone("SELECT id FROM procedures WHERE goal_key=?", (key,))
        if row:
            self.db.execute("UPDATE procedures SET steps=?, goal_text=?, source=?, updated=? WHERE id=?",
                            (json.dumps(steps, ensure_ascii=False), goal, source, now, row[0]))
        else:
            self.db.execute("INSERT INTO procedures (goal_key, goal_text, steps, source, created, updated) "
                            "VALUES (?,?,?,?,?,?)", (key, goal, json.dumps(steps, ensure_ascii=False), source, now, now))
        return True

    def find_procedure(self, goal_phrase: str) -> Optional[Dict]:
        key = set(self.goal_key(goal_phrase).split())
        if not key:
            return None
        best, best_score = None, 0
        for pid, gk, gt, steps, uses in self.db.fetchall("SELECT id, goal_key, goal_text, steps, uses FROM procedures"):
            have = set(gk.split())
            score = len(key & have)
            if score > best_score and score >= max(1, min(len(key), len(have)) - 0):
                best, best_score = {"id": pid, "goal": gt, "steps": json.loads(steps), "uses": uses}, score
        if best:
            self.db.execute("UPDATE procedures SET uses=uses+1, updated=? WHERE id=?", (time.time(), best["id"]))
            best["uses"] += 1
        return best

    # ═════════════ Консолидация (во сне) ═════════════
    def consolidate(self) -> Dict[str, int]:
        """Осторожно обобщает повторяющиеся личные события.
        Нужны три разных дня и три разных исходных сообщения; чужие истории
        и повторы одной реплики не становятся личным знанием. Старые эпизоды угасают."""
        made, faded = 0, 0
        rows = self.db.fetchall(
            "SELECT actor, action, COALESCE(object,''), COUNT(DISTINCT day) n "
            "FROM events WHERE consolidated=0 AND about_user=1 AND perspective='associated' "
            "AND actor IS NOT NULL AND actor NOT IN ('ты','вы') AND day IS NOT NULL AND day!='' "
            "GROUP BY actor, action, object HAVING n >= 3 "
            "AND COUNT(DISTINCT source_text) >= 3")
        for actor, action, obj, n in rows:
            # Не стираем индивидуальность участника: «твоя кошка» не превращается
            # автоматически в общее утверждение обо всех кошках.
            what = action + (" " + self.core.awareness._form(obj, "accs") if obj else "")
            self.core._current_user_text = f"обобщила {n} похожих случаев: {actor} — {what}"
            if self.core._learn_fact(actor, "CAN_DO", what, method="consolidated", confidence=0.7):
                made += 1
                self.db.execute(
                    "UPDATE events SET consolidated=1 WHERE actor=? AND action=? "
                    "AND COALESCE(object,'')=? AND about_user=1 "
                    "AND perspective='associated' AND day IS NOT NULL AND day!='' "
                    "AND consolidated=0",
                    (actor, action, obj)
                )
        self.core._last_statement = None
        # Угасание привязано ко времени, а не к числу запусков сна.
        # 0.9 за сутки: повторный запуск сна через минуту почти не меняет силу.
        now = time.time()
        # События собственной жизни не подлежат автоматическому угасанию.
        # Сила может снижаться только у неперсональных/обобщаемых записей;
        # autobiographical events remain retrievable even when old or rarely used.
        decay_rows = self.db.fetchall(
            "SELECT id, strength, last_decay_at FROM events "
            "WHERE consolidated=0 AND COALESCE(about_user, 0)=0"
        )
        for event_id, strength, last_decay_at in decay_rows:
            previous = float(last_decay_at or now)
            elapsed_days = max(0.0, (now - previous) / 86400.0)
            if elapsed_days <= 0:
                continue
            decayed = max(0.0, float(strength or 0.0) * (0.9 ** elapsed_days))
            self.db.execute(
                "UPDATE events SET strength=?, last_decay_at=? WHERE id=? AND consolidated=0",
                (decayed, now, event_id)
            )
        cutoff = now - 30 * 86400
        cur = self.db.fetchall(
            "SELECT id FROM events WHERE strength < 0.3 AND created < ? "
            "AND consolidated=0 AND COALESCE(about_user, 0)=0",
            (cutoff,)
        )
        for (eid,) in cur:
            self.db.execute("UPDATE events SET consolidated=2 WHERE id=?", (eid,))   # 2 = угасло (не удалено)
            faded += 1
        return {"generalized": made, "faded": faded}
