"""Рабочая память — то, что у Эхо «сейчас в голове» (лобная доля).

Короткая и живая: последние ~7 ходов разговора, о чём шла речь, чего хотел
собеседник каждой репликой, мой открытый вопрос, на котором я жду ответа.
Это не долговременная память (она в memory/): рабочая память живёт, пока идёт
разговор, и нужна, чтобы понимать «здесь и сейчас»:
  «О чём мы говорили?», «Зачем я это спросил?», «Что ты сейчас делаешь?».
"""
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, List, Optional

CAPACITY = 7          # ёмкость рабочей памяти — около семи элементов


@dataclass
class Turn:
    text: str
    intent: str = ""              # чего хотел собеседник (метка из mind/intent.py)
    intent_text: str = ""         # то же словами: «узнать, умеет ли страус летать»
    wants: str = ""               # чего он хотел от меня, если просил: «чтобы я принесла мяч»
    topic: Optional[str] = None
    reply: str = ""
    mechanism: str = ""
    claims: list = field(default_factory=list)
    ts: float = field(default_factory=time.time)


class WorkingMemory:
    def __init__(self, capacity: int = CAPACITY):
        self.turns: Deque[Turn] = deque(maxlen=capacity)
        self.topics: Deque[str] = deque(maxlen=capacity)
        self.started = time.time()

    # ─── запись ─────────────────────────────────────────────────
    def open(self, text: str) -> Turn:
        t = Turn(text=text.strip())
        self.turns.append(t)
        return t

    @property
    def current(self) -> Optional[Turn]:
        return self.turns[-1] if self.turns else None

    def close(self, reply: str, mechanism: str = ""):
        t = self.current
        if t is not None:
            t.reply, t.mechanism = reply, mechanism

    def set_topic(self, topic: Optional[str]):
        if not topic:
            return
        if self.current is not None:
            self.current.topic = topic
        if not self.topics or self.topics[-1] != topic:
            if topic in self.topics:
                self.topics.remove(topic)
            self.topics.append(topic)

    # ─── чтение ─────────────────────────────────────────────────
    def previous(self, skip: int = 1) -> Optional[Turn]:
        """Ход до текущего (skip=1 — предыдущий)."""
        items = list(self.turns)
        idx = len(items) - 1 - skip
        return items[idx] if idx >= 0 else None

    def recent(self, n: int = CAPACITY, include_current: bool = False) -> List[Turn]:
        items = list(self.turns)
        if not include_current and items:
            items = items[:-1]
        return items[-n:]

    def intents(self, n: int = 3) -> List[str]:
        return [t.intent for t in self.recent(n) if t.intent]

    def last_wish(self) -> Optional[Turn]:
        for t in reversed(self.recent()):
            if t.wants:
                return t
        return None

    def recent_topics(self, n: int = 3) -> List[str]:
        return list(self.topics)[-n:]

    def summary(self) -> str:
        parts = []
        if self.topics:
            parts.append("в голове: " + ", ".join(self.recent_topics()))
        cur = self.current
        if cur is not None and cur.intent_text:
            parts.append("собеседник хочет " + cur.intent_text)
        return "; ".join(parts)
