# echo_core/persons.py
"""
Persons — Эхо различает людей (и другие ИИ) как отдельные личности.

Раньше был один безымянный «собеседник» и одно сохранённое имя: если представлялся
другой человек, его имя просто затирало прежнее, а чужие вкусы смешивались с твоими.

Теперь у каждого своя карточка: имя, кто он (человек или ИИ), когда познакомились,
когда виделись, сколько разговаривали — и свои факты в памяти (узел «собеседник <имя>»).
Эхо знает, кто с ней говорит СЕЙЧАС, и может говорить о других в третьем лице.
"""
import json
import re
import time
from typing import Dict, List, Optional

from echo_core.causal_graph import normalize

GENERIC = "собеседник"
RECOGNIZE_WINDOW = 30 * 60


def node_for(name: Optional[str]) -> str:
    return f"{GENERIC} {normalize(name)}" if name else GENERIC


class Persons:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS persons (
                   node TEXT PRIMARY KEY, name TEXT, aliases TEXT, kind TEXT DEFAULT 'человек',
                   first_met REAL, last_seen REAL, talks INTEGER DEFAULT 0)""")
        self._migrate()
        self._repair_current_person()
        self._session_started = False
        self._previous_last_seen = None
        self.session_start = time.time()
        self.guess: Optional[str] = None
        self._start_session()

    def _last_person(self) -> Optional[str]:
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='last_person'")
        node = row[0] if row and row[0] else None
        if node and self.name_of(node):
            return node
        row = self.db.fetchone(
            "SELECT node FROM persons WHERE name IS NOT NULL AND TRIM(name) != '' "
            "ORDER BY last_seen DESC LIMIT 1"
        )
        return row[0] if row else None

    def _start_session(self):
        """Use a recently seen name directly; after a long pause, ask to confirm it."""
        current = self.current
        named = current if current != GENERIC and self.name_of(current) else self._last_person()
        if not named:
            return
        last_seen = self.info(named).get("last_seen") or 0
        if time.time() - float(last_seen) < RECOGNIZE_WINDOW:
            if current != named:
                self._set_current(named)
            return
        self.guess = named
        self._ensure(GENERIC, None)
        self._set_current(GENERIC)
        self.db.execute(
            "INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('last_person', ?)",
            (named,),
        )

    @property
    def guess_name(self) -> Optional[str]:
        return self.name_of(self.guess) if self.guess else None

    def confirm_guess(self) -> Optional[str]:
        node, self.guess = self.guess, None
        if not node:
            return None
        self.switch_to(node)
        return self.name_of(node)

    # ─── перенос старого «собеседника» в личную карточку ───
    def _migrate(self):
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key='persons_v1'"):
            return
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='user_name'")
        name = row[0] if row and row[0] else None
        first = self.db.fetchone("SELECT MIN(created) FROM learning_journal WHERE method NOT IN ('innate')")
        first_met = first[0] if first and first[0] else time.time()
        node = node_for(name)
        self._ensure(node, name, first_met=first_met)
        if name:
            self._move_facts(GENERIC, node)
            st = self.db.fetchone("SELECT value FROM persistent_state WHERE key='user_state'")
            if st and st[0]:
                self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                                (f"user_state:{node}", st[0]))
        self._set_current(node)
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('persons_v1', '1')")

    def _repair_current_person(self):
        """
        Восстанавливает указатель на текущего собеседника после миграций/обновлений.

        persons_v1 мог быть отмечен в БД раньше, чем current_person стал надёжно
        сохраняться. В таком случае старая карточка user_name оставалась, но
        current возвращал безымянный узел «собеседник», из-за чего Эхо теряла
        имя уже знакомого человека при новом запуске.
        """
        current_row = self.db.fetchone(
            "SELECT value FROM persistent_state WHERE key='current_person'"
        )
        current = current_row[0] if current_row and current_row[0] else None
        legacy_row = self.db.fetchone(
            "SELECT value FROM persistent_state WHERE key='user_name'"
        )
        legacy_name = legacy_row[0].strip() if legacy_row and legacy_row[0] else None

        current_exists = bool(
            current and self.db.fetchone("SELECT 1 FROM persons WHERE node=?", (current,))
        )

        # Существующий именованный выбор важнее устаревшей legacy-копии имени.
        if current_exists and current != GENERIC:
            if legacy_name and not self.name_of(current):
                self.db.execute("UPDATE persons SET name=? WHERE node=?", (legacy_name, current))
            return

        # Если указатель отсутствует/сброшен на общий узел, восстанавливаем
        # последнего известного собеседника из прежнего persistent_state.
        if legacy_name:
            node = self.find(legacy_name) or node_for(legacy_name)
            self._ensure(node, legacy_name)
            if not self.name_of(node):
                self.db.execute("UPDATE persons SET name=? WHERE node=?", (legacy_name, node))
            if node != GENERIC:
                self._move_facts(GENERIC, node)
                old_state = self.db.fetchone(
                    "SELECT value FROM persistent_state WHERE key='user_state'"
                )
                if old_state and old_state[0]:
                    self.db.execute(
                        "INSERT OR IGNORE INTO persistent_state (key, value) VALUES (?, ?)",
                        (f"user_state:{node}", old_state[0])
                    )
            if current != node:
                self._set_current(node)
                self.core.logger.info(
                    f"[Люди] Восстановлен текущий собеседник из старой записи: {legacy_name}"
                )
            return

        # Если указатель потерян, но в карточках ровно один именованный человек,
        # восстановление однозначно. При нескольких людях не угадываем.
        if not current_exists:
            named = self.db.fetchall(
                "SELECT node FROM persons WHERE name IS NOT NULL AND TRIM(name) != ''"
            )
            if len(named) == 1:
                self._set_current(named[0][0])
                self.core.logger.info(
                    f"[Люди] Восстановлен единственный известный собеседник: {self.name_of(named[0][0])}"
                )
                return

        if not current_exists:
            self._ensure(GENERIC, None)
            self._set_current(GENERIC)

    def _move_facts(self, old: str, new: str):
        self.db.execute("UPDATE learning_journal SET subject=? WHERE subject=?", (new, old))
        self.db.execute("UPDATE OR IGNORE causal_edges SET source_concept=? WHERE source_concept=?", (new, old))
        self.db.execute("DELETE FROM causal_edges WHERE source_concept=?", (old,))

    def _ensure(self, node: str, name: Optional[str], kind: str = "человек", first_met: float = None):
        row = self.db.fetchone("SELECT name FROM persons WHERE node=?", (node,))
        if not row:
            now = time.time()
            self.db.execute("INSERT INTO persons (node, name, aliases, kind, first_met, last_seen, talks) "
                            "VALUES (?,?,?,?,?,?,0)", (node, name, "[]", kind, first_met or now, now))
        elif name and not row[0]:
            # Карточка могла появиться как безымянный узел до сохранения имени.
            self.db.execute("UPDATE persons SET name=? WHERE node=?", (name, node))

    # ─── кто сейчас говорит ───
    @property
    def current(self) -> str:
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='current_person'")
        return row[0] if row and row[0] else GENERIC

    def _set_current(self, node: str):
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('current_person', ?)", (node,))
        name = self.name_of(node)
        if name:   # старое ядро тоже знает имя текущего собеседника («Как меня зовут?»)
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('user_name', ?)", (name,))
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('last_person', ?)", (node,))
        else:
            self.db.execute("DELETE FROM persistent_state WHERE key='user_name'")

    def name_of(self, node: str) -> Optional[str]:
        row = self.db.fetchone("SELECT name FROM persons WHERE node=?", (node,))
        return row[0] if row else None

    def info(self, node: str) -> Dict:
        row = self.db.fetchone("SELECT node, name, aliases, kind, first_met, last_seen, talks FROM persons WHERE node=?",
                               (node,))
        if not row:
            return {}
        return dict(zip(("node", "name", "aliases", "kind", "first_met", "last_seen", "talks"), row))

    def all(self) -> List[Dict]:
        return [self.info(r[0]) for r in self.db.fetchall("SELECT node FROM persons ORDER BY first_met")]

    def find(self, name: str) -> Optional[str]:
        n = normalize(name)
        for node, pname, aliases in self.db.fetchall("SELECT node, name, aliases FROM persons"):
            names = {normalize(pname or "")} | {normalize(a) for a in json.loads(aliases or "[]")}
            if n in names:
                return node
        # склонения: «Сёмы», «Сёме» → «Сёма»
        morph = self.core._get_morph_safe()
        if morph:
            for p in morph.parse(name)[:3]:
                lemma = normalize(p.normal_form)
                for node, pname, aliases in self.db.fetchall("SELECT node, name, aliases FROM persons"):
                    if normalize(pname or "") == lemma:
                        return node
        return None

    @property
    def previous_last_seen(self) -> Optional[float]:
        """Время последней встречи до начала текущей сессии."""
        return self._previous_last_seen

    def touch(self):
        """Начало разговора: отметить встречу (один раз за сессию)."""
        if not self._session_started:
            row = self.db.fetchone("SELECT last_seen FROM persons WHERE node=?", (self.current,))
            self._previous_last_seen = float(row[0]) if row and row[0] else None
            self._session_started = True
            self.db.execute("UPDATE persons SET talks=talks+1 WHERE node=?", (self.current,))
        self.db.execute("UPDATE persons SET last_seen=? WHERE node=?", (time.time(), self.current))

    # ─── смена собеседника и имена ───
    def introduce(self, name: str, kind: str = "человек") -> Dict:
        """Новый человек представился. Прежнего собеседника не трогаем — он остаётся в памяти."""
        node = self.find(name) or node_for(name)
        existed = bool(self.db.fetchone("SELECT 1 FROM persons WHERE node=?", (node,)))
        self._ensure(node, name, kind=kind)
        if kind != "человек":
            self.db.execute("UPDATE persons SET kind=? WHERE node=?", (kind, node))
        prev = self.current
        self.guess = None
        self._set_current(node)
        self._session_started = False
        self.touch()
        return {"node": node, "new": not existed, "prev": prev, "prev_name": self.name_of(prev)}

    def switch_to(self, node: str):
        prev = self.current
        self.guess = None
        self._set_current(node)
        self._session_started = False
        last = self.info(node).get("last_seen")
        self.touch()
        return {"prev": prev, "last_seen": last}

    def rename_current(self, name: str):
        """«Я ошиблась в имени» — тот же человек, другое имя."""
        old = self.current
        self.guess = None
        new = node_for(name)
        if old == new:
            return
        info = self.info(old)
        self._ensure(new, name, kind=info.get("kind") or "человек", first_met=info.get("first_met"))
        aliases = json.loads(info.get("aliases") or "[]") + ([info["name"]] if info.get("name") else [])
        self.db.execute("UPDATE persons SET aliases=?, talks=talks+? WHERE node=?",
                        (json.dumps(aliases, ensure_ascii=False), info.get("talks") or 0, new))
        self._move_facts(old, new)
        st = self.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (f"user_state:{old}",))
        if st:
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)", (f"user_state:{new}", st[0]))
        self.db.execute("DELETE FROM persons WHERE node=?", (old,))
        self._set_current(new)

    def set_kind(self, node: str, kind: str):
        self.db.execute("UPDATE persons SET kind=? WHERE node=?", (kind, node))
