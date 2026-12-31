"""Свидетельства и доверие: насколько Эхо уверена в факте и почему.

Механизм взят из NARS (Non-Axiomatic Reasoning System, Пей Ван; формулы — как в OpenNARS for
Applications, лицензия MIT) и переложен на язык Эхо. Главная мысль: уверенность — это не одно
число, которое перезаписывается последним, кто сказал, а накопленные СВИДЕТЕЛЬСТВА «за» и «против».

  w+  — сколько свидетельств «за»,  w− — «против»,  w = w+ + w−
  частота     f = w+ / w            (насколько свидетельства согласны)
  уверенность c = w / (w + k)       (сколько их вообще; k = 1 — «одно свидетельство — половина уверенности»)
  ожидание    e = c · (f − ½) + ½   (одно число для решения «да/нет/не знаю»; 0.5 — ничего не известно)

Чем это отличается от простого счётчика повторов:
  * свидетельства считаются по НЕЗАВИСИМЫМ источникам. Учитель, повторивший факт десять раз, —
    это почти одно свидетельство (каждый повтор весит вдвое меньше предыдущего, всего от одного
    источника — не больше 2× его веса). Человек плюс учитель — два разных свидетельства;
  * у источников разный вес (WEIGHT): одно слово человека весит как 16 слов ИИ-учителя;
  * «нет» не стирает «да», а добавляет свидетельство против: частота падает, и Эхо видит,
    что мнения расходятся;
  * вывод по цепочке ослабляет уверенность (дедукция NARS): f = f1·f2, c = f1·f2·c1·c2.
"""
import time
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize

K = 1.0                       # «горизонт свидетельств»: одно полное свидетельство = уверенность 0.5
REPEAT_DECAY = 0.5            # каждый повтор того же источника весит вдвое меньше
SOURCE_CAP = 2.0              # от одного источника — не больше 2× его веса

# вес одного свидетельства от источника. Подобран так, чтобы ОДНО свидетельство давало привычное
# доверие Эхо: человек — 0.9, внешняя база — 0.75, ИИ-учитель — 0.6, вывод — 0.55, врождённое — 0.95
# (ожидание e = ½ + ½·c, c = w/(w+1) → w = c/(1−c), c = 2·доверие − 1).
WEIGHT = {
    "innate": 9.0,            # врождённое знание                     → 0.95
    "person": 4.0,            # человек сказал сам                    → 0.9
    "correction": 4.0,        # человек поправил                      → 0.9
    "confirmed": 9.0,         # человек подтвердил то, что было от учителя → 0.95
    "external": 1.0,          # внешняя база (ConceptNet)             → 0.75
    "thesaurus": 3.0,         # тезаурус, составленный лингвистами    → 0.875
    "ai_teacher": 0.25,       # ИИ-учитель: принимаем, но мало доверяем → 0.6
    "inference": 0.111,       # вывела сама                           → 0.55
}

SOURCE_RU = {
    "innate": "это я знаю изначально",
    "person": "мне это говорили",
    "correction": "меня так поправили",
    "confirmed": "это подтвердил человек",
    "external": "это из внешней базы знаний",
    "thesaurus": "это из словаря",
    "ai_teacher": "это рассказал ИИ-учитель",
    "inference": "это я вывела сама",
}


def truth(w_plus: float, w_minus: float) -> Tuple[float, float]:
    """(частота, уверенность) по свидетельствам."""
    w = w_plus + w_minus
    if w <= 0:
        return 0.5, 0.0
    return w_plus / w, w / (w + K)


def expectation(f: float, c: float) -> float:
    return c * (f - 0.5) + 0.5


def deduction(f1: float, c1: float, f2: float, c2: float) -> Tuple[float, float]:
    """«Кит — млекопитающее» + «млекопитающее дышит воздухом» → «кит дышит воздухом», слабее обоих."""
    f = f1 * f2
    return f, f * c1 * c2


def revision(f1: float, c1: float, f2: float, c2: float) -> Tuple[float, float]:
    """Слить два независимых мнения об одном и том же (NARS revision)."""
    w1, w2 = K * c1 / (1 - c1) if c1 < 1 else 1e9, K * c2 / (1 - c2) if c2 < 1 else 1e9
    w = w1 + w2
    f = (w1 * f1 + w2 * f2) / w
    return f, w / (w + K)


def source_kind(method: str) -> str:
    m = (method or "").lower()
    if m.startswith("innate"):
        return "innate"
    if m.startswith(("ai_teacher", "teacher")):
        return "ai_teacher"
    if m.startswith(("conceptnet", "import", "external")):
        return "external"
    if m.startswith("thesaurus"):
        return "thesaurus"
    if m.startswith(("confirmed",)):
        return "confirmed"
    if m.startswith(("correction",)):
        return "correction"
    if m.startswith(("self", "induction", "inference", "hypothesis", "review")):
        return "inference"
    return "person"


class Evidence:
    def __init__(self, db):
        self.db = db
        self.db.execute("""CREATE TABLE IF NOT EXISTS fact_evidence (
            subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL,
            source TEXT NOT NULL,           -- кто: «человек:сёма», «ai_teacher», «external»…
            kind TEXT NOT NULL,             -- вид источника — от него вес
            w_plus REAL DEFAULT 0, w_minus REAL DEFAULT 0,
            times_plus INTEGER DEFAULT 0, times_minus INTEGER DEFAULT 0,
            updated REAL,
            PRIMARY KEY (subject, relation, object, source))""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_evidence_fact ON fact_evidence(subject, relation, object)")

    def backfill(self):
        """Однократно: свидетельства для фактов, выученных до появления этого механизма (по журналу)."""
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key='migr_evidence_v1'"):
            return 0
        n = 0
        try:
            rows = self.db.fetchall("SELECT subject, relation, object, method FROM learning_journal "
                                    "WHERE status IN ('active','confirmed') ORDER BY created")
        except Exception:
            rows = []
        for subj, rel, obj, method in rows:
            self.add(subj, rel, obj, method or "statement")
            n += 1
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('migr_evidence_v1', ?)", (str(n),))
        return n

    @staticmethod
    def _key(subject: str, relation: str, obj: str) -> Tuple[str, str, str, bool]:
        rel = (relation or "").upper()
        positive = not rel.startswith("NOT_")
        return normalize(subject), rel[4:] if not positive else rel, normalize(obj), positive

    def add(self, subject: str, relation: str, obj: str, method: str, who: str = "") -> float:
        """Новое свидетельство. Возвращает ожидание (0..1) для этого утверждения (с учётом «не»)."""
        s, rel, o, positive = self._key(subject, relation, obj)
        kind = source_kind(method)
        source = f"{kind}:{who}" if who and kind in ("person", "correction", "confirmed") else kind
        base = WEIGHT.get(kind, 1.0)
        row = self.db.fetchone("SELECT w_plus, w_minus, times_plus, times_minus FROM fact_evidence "
                               "WHERE subject=? AND relation=? AND object=? AND source=?", (s, rel, o, source))
        wp, wm, tp, tm = row if row else (0.0, 0.0, 0, 0)
        # один и тот же источник, сказавший обратное, передумал или поправился: его прежнее слово снимается
        if positive:
            wp = min(base * SOURCE_CAP, wp + base * (REPEAT_DECAY ** tp))
            tp += 1
            wm, tm = 0.0, 0
        else:
            wm = min(base * SOURCE_CAP, wm + base * (REPEAT_DECAY ** tm))
            tm += 1
            wp, tp = 0.0, 0
        self.db.execute("INSERT OR REPLACE INTO fact_evidence (subject, relation, object, source, kind, w_plus, "
                        "w_minus, times_plus, times_minus, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (s, rel, o, source, kind, wp, wm, tp, tm, time.time()))
        e = self.expect(s, rel, o)
        return e if positive else 1.0 - e

    def stats(self, subject: str, relation: str, obj: str) -> Optional[Dict]:
        s, rel, o, positive = self._key(subject, relation, obj)
        rows = self.db.fetchall("SELECT source, kind, w_plus, w_minus FROM fact_evidence "
                                "WHERE subject=? AND relation=? AND object=?", (s, rel, o))
        if not rows:
            return None
        wp = sum(r[2] for r in rows)
        wm = sum(r[3] for r in rows)
        f, c = truth(wp, wm)
        if not positive:
            f = 1.0 - f
        return {"f": f, "c": c, "e": expectation(f, c), "w_plus": wp if positive else wm,
                "w_minus": wm if positive else wp,
                "for": [(r[0], r[1]) for r in rows if (r[2] if positive else r[3]) > 0],
                "against": [(r[0], r[1]) for r in rows if (r[3] if positive else r[2]) > 0]}

    def expect(self, subject: str, relation: str, obj: str) -> float:
        st = self.stats(subject, relation, obj)
        return st["e"] if st else 0.5

    def explain(self, subject: str, relation: str, obj: str) -> Optional[Tuple[float, str]]:
        """(ожидание, объяснение по-русски) — для «откуда я знаю» в обдумывании ответа."""
        st = self.stats(subject, relation, obj)
        if not st:
            return None
        kinds = []
        for src, kind in st["for"]:
            text = SOURCE_RU.get(kind, "мне это говорили")
            if kind in ("person", "correction", "confirmed") and ":" in src:
                name = src.split(":", 1)[1].replace("собеседник", "").strip()
                if name:
                    n = name.capitalize()
                    text = {"person": f"так говорит {n}", "correction": f"так поправляет {n}",
                            "confirmed": f"это подтверждает {n}"}[kind]
            if text not in kinds:
                kinds.append(text)
        why = "; ".join(kinds) if kinds else "свидетельств «за» нет"
        if st["against"]:
            why += f"; но есть и свидетельства против ({len(st['against'])})"
        if len(st["for"]) == 1 and st["for"][0][1] == "ai_teacher":
            why += ", и никто не проверял"
        return st["e"], why

    def disputed(self, subject: str, relation: str, obj: str) -> bool:
        st = self.stats(subject, relation, obj)
        return bool(st and st["w_plus"] > 0 and st["w_minus"] > 0)
