"""Доступность воспоминаний: что вспоминается первым, а что «бледнеет».

Механизм взят из когнитивной архитектуры ACT-R (Андерсон): сила следа в памяти растёт от
каждого использования и спадает со временем по степенному закону — так же, как у людей.

  B = ln( n / (1 − d) ) − d · ln(L)          (приближение Петрова для «base-level activation»)
     n — сколько раз факт использовался (выучен, вспомнен в ответе, подтверждён),
     L — сколько часов прошло с тех пор, как он появился,
     d — скорость забывания (0.5, как в большинстве моделей ACT-R).

Забывание здесь НЕ удаляет факт. Бледный факт просто реже приходит в голову сам: в описании
«что такое X» первыми идут живые знания, а давно не нужные отодвигаются. Спросят прямо —
Эхо найдёт и его, и он снова станет ярче.
"""
import math
import time
from typing import Iterable, List, Tuple

from echo_core.causal_graph import normalize

D = 0.5                 # скорость забывания
MIN_HOURS = 1 / 60      # не меньше минуты: только что выученное — самое яркое, но не бесконечно


class Activation:
    def __init__(self, db):
        self.db = db
        self.db.execute("""CREATE TABLE IF NOT EXISTS fact_use (
            subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL,
            uses INTEGER DEFAULT 0, created REAL, last_used REAL,
            PRIMARY KEY (subject, relation, object))""")

    def use(self, subject: str, relation: str, obj: str, now: float = None):
        now = now or time.time()
        s, r, o = normalize(subject), (relation or "").upper(), normalize(obj)
        if not s or not o:
            return
        row = self.db.fetchone("SELECT uses FROM fact_use WHERE subject=? AND relation=? AND object=?", (s, r, o))
        if row:
            self.db.execute("UPDATE fact_use SET uses=uses+1, last_used=? WHERE subject=? AND relation=? AND object=?",
                            (now, s, r, o))
        else:
            self.db.execute("INSERT INTO fact_use (subject, relation, object, uses, created, last_used) "
                            "VALUES (?,?,?,1,?,?)", (s, r, o, now, now))

    def use_claims(self, claims: Iterable[dict]):
        """Каждое звено рассуждения, которое пригодилось для ответа, становится ярче."""
        for c in claims or []:
            path = c.get("path") or []
            link = c.get("link", "IS_A")
            for a, b in zip(path, path[1:]):
                self.use(a, link, b)
            holder = path[-1] if path else c.get("s")
            if c.get("rel") and holder and c.get("o"):
                rel = c["rel"] if c.get("verdict", True) else "NOT_" + c["rel"]
                self.use(holder, rel, c["o"])

    @staticmethod
    def strength(uses: int, created: float, now: float) -> float:
        hours = max(MIN_HOURS, (now - created) / 3600.0)
        return math.log(max(1, uses) / (1 - D)) - D * math.log(hours)

    def of(self, subject: str, relation: str, obj: str, now: float = None) -> float:
        now = now or time.time()
        row = self.db.fetchone("SELECT uses, created FROM fact_use WHERE subject=? AND relation=? AND object=?",
                               (normalize(subject), (relation or "").upper(), normalize(obj)))
        if not row:
            return -10.0           # ни разу не использовался — где-то на дне памяти (импорт, ConceptNet)
        return self.strength(row[0], row[1], now)

    def rank(self, items: List[Tuple[str, str, str]]) -> List[Tuple[str, str, str]]:
        """Самые живые — вперёд. Порядок среди равных сохраняется."""
        now = time.time()
        scored = [(self.of(s, r, o, now), i, (s, r, o)) for i, (s, r, o) in enumerate(items)]
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [x[2] for x in scored]
