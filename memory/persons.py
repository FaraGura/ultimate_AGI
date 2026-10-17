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
        self._session_started = False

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

    def _move_facts(self, old: str, new: str):
        self.db.execute("UPDATE learning_journal SET subject=? WHERE subject=?", (new, old))
        self.db.execute("UPDATE OR IGNORE causal_edges SET source_concept=? WHERE source_concept=?", (new, old))
        self.db.execute("DELETE FROM causal_edges WHERE source_concept=?", (old,))

    def _ensure(self, node: str, name: Optional[str], kind: str = "человек", first_met: float = None):
        if not self.db.fetchone("SELECT 1 FROM persons WHERE node=?", (node,)):
            now = time.time()
            self.db.execute("INSERT INTO persons (node, name, aliases, kind, first_met, last_seen, talks) "
                            "VALUES (?,?,?,?,?,?,0)", (node, name, "[]", kind, first_met or now, now))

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

    def touch(self):
        """Начало разговора: отметить встречу (один раз за сессию)."""
        if not self._session_started:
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
        self._set_current(node)
        self._session_started = False
        self.touch()
        return {"node": node, "new": not existed, "prev": prev, "prev_name": self.name_of(prev)}

    def switch_to(self, node: str):
        prev = self.current
        self._set_current(node)
        self._session_started = False
        last = self.info(node).get("last_seen")
        self.touch()
        return {"prev": prev, "last_seen": last}

    def rename_current(self, name: str):
        """«Я ошиблась в имени» — тот же человек, другое имя."""
        old = self.current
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
