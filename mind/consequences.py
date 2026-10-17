"""Оценка последствий своих действий.

У каждого механизма ответа есть надёжность — выученная, а не заданная: её
двигает реакция собеседника. Поправили («неправильно», «нет, страус не летает»)
— надёжность падает; подтвердили — растёт; ответ прошёл без возражений — растёт
чуть-чуть.

Перед ответом с утверждениями Эхо прикидывает последствия двух ходов:
  сразу:   P(верно) = надёжность способа
  подумав: P(верно) выше (внутренний диалог ловит часть ошибок), но это время и силы
  ценность = P(верно)·радость − P(ошибки)·недовольство [− цена раздумья]
Цена раздумья зависит от сил: уставшей Эхо думать дороже.
"""
from typing import Dict, Optional, Tuple

GAIN = 1.0           # собеседник рад верному ответу
LOSS = 1.5           # ошибка: поправит, будет недоволен, придётся разбираться
BASE_COST = 0.10     # цена раздумья при полных силах
TIRED_COST = 0.25    # добавка, когда сил нет
PRIOR = {"fast": (2.0, 1.0), "deliberate": (3.0, 1.0)}
IMPLICIT_OK = 0.3    # ответ прошёл без возражений — слабое подтверждение


class Reliability:
    def __init__(self, db):
        self.db = db
        self.db.execute("""CREATE TABLE IF NOT EXISTS mind_reliability (
                               mechanism TEXT, mode TEXT, ok REAL DEFAULT 0, bad REAL DEFAULT 0,
                               PRIMARY KEY (mechanism, mode))""")

    def stats(self, mechanism: str, mode: str) -> Tuple[float, float]:
        row = self.db.fetchone("SELECT ok, bad FROM mind_reliability WHERE mechanism=? AND mode=?", (mechanism, mode))
        return (row[0], row[1]) if row else (0.0, 0.0)

    def get(self, mechanism: str, mode: str = "fast") -> float:
        a, b = PRIOR.get(mode, (2.0, 1.0))
        ok, bad = self.stats(mechanism, mode)
        if mode == "deliberate":
            # раздумье не хуже, чем ответ сразу: априори ловит половину его ошибок
            fast = self.get(mechanism, "fast")
            prior_mean = fast + (1 - fast) * 0.5
            a, b = 4 * prior_mean, 4 * (1 - prior_mean)
        return (a + ok) / (a + b + ok + bad)

    def update(self, mechanism: str, mode: str, success: bool, weight: float = 1.0):
        self.db.execute("INSERT OR IGNORE INTO mind_reliability (mechanism, mode, ok, bad) VALUES (?, ?, 0, 0)",
                        (mechanism, mode))
        col = "ok" if success else "bad"
        self.db.execute(f"UPDATE mind_reliability SET {col}={col}+? WHERE mechanism=? AND mode=?",
                        (weight, mechanism, mode))

    def experience(self, mechanism: str) -> int:
        return int(sum(self.stats(mechanism, "fast")) + sum(self.stats(mechanism, "deliberate")))


def decide(rel: Reliability, mechanism: str, energy: float) -> Dict:
    """Ответить сразу или подумать — по ожидаемым последствиям."""
    r_fast = rel.get(mechanism, "fast")
    r_slow = rel.get(mechanism, "deliberate")
    cost = BASE_COST + TIRED_COST * (1.0 - max(0.0, min(1.0, energy)))
    ev_fast = r_fast * GAIN - (1 - r_fast) * LOSS
    ev_slow = r_slow * GAIN - (1 - r_slow) * LOSS - cost
    mode = "deliberate" if ev_slow > ev_fast else "fast"
    return {"mode": mode, "r_fast": round(r_fast, 3), "r_slow": round(r_slow, 3), "cost": round(cost, 3),
            "ev_fast": round(ev_fast, 3), "ev_slow": round(ev_slow, 3)}


def percent(x: float) -> str:
    return f"{int(round(100 * x))}%"


def classify_feedback(lex, words, negated: bool) -> Optional[int]:
    """+1 — подтверждение, −1 — поправка, None — это не оценка. Только по значениям слов."""
    right = lex.any_in(words, "RIGHT")
    wrong = lex.any_in(words, "WRONG")
    if not right and not wrong:
        return None
    score = len(right) - len(wrong)
    if negated and right and not wrong:
        score = -score                  # «не правильно», «ты не права»
    elif negated and wrong and not right:
        score = -score                  # «ты не ошиблась»
    if score == 0:
        first = words[0] if words else ""
        score = 1 if lex.has(first, "RIGHT") else -1 if lex.has(first, "WRONG") else 0
    return (1 if score > 0 else -1) if score else None
