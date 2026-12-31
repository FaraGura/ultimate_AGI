"""Тезаурус: словарь смыслов, из которого Эхо сама достаёт знания о незнакомом слове.

Данные — RuWordNet 2.0 (составлен лингвистами): 60 тыс. смысловых групп, 154 тыс. слов,
связи «это вид чего», «часть чего», «противоположность», «причина → следствие».
Собраны в формат Эхо скриптом tools/build_thesaurus.py → data/thesaurus/thesaurus.db.

Эхо не вливает в себя весь словарь (это 150 тысяч чужих фактов, многие о редких значениях).
Она заглядывает в него, когда встречает слово, о котором ничего не знает, — как ребёнок,
который спрашивает взрослого, — и берёт себе только нужное значение и ближайшие связи.

Многозначность. У «кошки» есть значения «семейство кошачьих» и «кошки для лазания», у «носа» —
«орган обоняния», «носовая часть», «носок обуви». Значение выбирается:
  1. по тому, что Эхо уже знает о слове и о соседних словах разговора (совпадения в родословной смысла);
  2. по миру трёхлетки: смыслы, ведущие к «животному», «части тела», «еде», «игрушке», «предмету»…,
     предпочтительнее технических и переносных;
  3. смысл, названный самим словом («КОТЕНОК»), — предпочтительнее составного.
"""
import os
import re
import sqlite3
import threading
from typing import Dict, List, Optional, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "data", "thesaurus")
PATH = os.path.join(DIR, "thesaurus.db")

# мир трёхлетки: к чему ведут «детские» значения слов
TODDLER_WORLD = {
    "животное": 3, "млекопитающее": 2, "птица": 2, "рыба": 2, "насекомое": 2, "живое существо": 2,
    "организм": 1, "орган живого организма": 3, "часть тела": 3, "орган": 2, "часть тела животного": 3, "пища": 3, "еда": 3,
    "продукт питания": 2, "фрукт": 2, "овощ": 2, "растение": 2, "дерево": 1, "цветок": 1,
    "игрушка": 3, "одежда": 2, "обувь": 2, "посуда": 2, "мебель": 2, "предмет": 1, "вещь": 1,
    "инструмент": 1, "транспортное средство": 1, "человек": 2, "ребенок": 2, "член семьи": 2,
    "родственник": 2, "явление природы": 2, "атмосферные осадки": 2, "погода": 2, "вода": 1,
    "жилое помещение": 1, "здание": 1, "помещение": 1, "цвет": 2, "звук": 1, "движение, перемещение": 1,
    "чувство": 1, "эмоция": 1, "водоем": 1, "небесное тело": 1, "свойство, характеристика": 1,
}
TODDLER_KEYS = {"животн", "птица", "птицы", "рыба", "насеко", "человек", "ребенок", "растен"}
PHYSICAL = {"температуре": 3.0, "размеру": 2.0, "величине": 2.0, "весу": 2.0, "вкусу": 2.0, "форме": 1.0, "цвету": 1.0}
ABSTRACT = {"абстрактная сущность", "деятельность", "труд", "обстоятельства", "межличностные отношения",
            "социальная сущность", "интеллектуальная деятельность", "группа людей", "совокупность людей"}
STOP_SENSE = re.compile(r"\b(летательн|аппарат|механизм|деталь устройства|партии|организации|движения|"
                        r"прическ|техническ|жаргон|спорт)\w*", re.IGNORECASE)


def key(word: str) -> str:
    return (word or "").lower().replace("ё", "е").strip()


def clean(title: str) -> str:
    """«СООРУЖЕНИЕ, ПОСТРОЙКА» → «сооружение»; «ДОМ (СВОЕ ЖИЛЬЕ)» → «дом»."""
    t = re.sub(r"\s*\(.*?\)\s*", " ", title or "").split(",")[0]
    return re.sub(r"\s+", " ", t).strip().lower()


def _assemble():
    """База хранится кусками (thesaurus.db.part0, part1…) — так её проще переносить. Собрать при первом запуске."""
    if os.path.exists(PATH) or not os.path.exists(PATH + ".part0"):
        return
    tmp = PATH + ".tmp"
    with open(tmp, "wb") as out:
        i = 0
        while os.path.exists(f"{PATH}.part{i}"):
            with open(f"{PATH}.part{i}", "rb") as f:
                out.write(f.read())
            i += 1
    os.replace(tmp, PATH)


class Thesaurus:
    _lock = threading.Lock()

    def __init__(self, path: str = PATH):
        self.path = path
        self._db = None

    def available(self) -> bool:
        return os.path.exists(self.path) or os.path.exists(self.path + ".part0")

    @property
    def db(self):
        if self._db is None:
            with self._lock:
                _assemble()
                self._db = sqlite3.connect(self.path, check_same_thread=False)
        return self._db

    # ─── поиск ───
    def senses(self, word: str) -> List[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT synset FROM word WHERE word=?", (key(word),))]

    def title(self, syn: str) -> str:
        r = self.db.execute("SELECT title FROM synset WHERE id=?", (syn,)).fetchone()
        return r[0] if r else ""

    def pos(self, syn: str) -> str:
        r = self.db.execute("SELECT pos FROM synset WHERE id=?", (syn,)).fetchone()
        return r[0] if r else ""

    def related(self, syn: str, typ: str, reverse: bool = False) -> List[str]:
        if reverse:
            return [r[0] for r in self.db.execute("SELECT a FROM rel WHERE b=? AND type=?", (syn, typ))]
        return [r[0] for r in self.db.execute("SELECT b FROM rel WHERE a=? AND type=?", (syn, typ))]

    def ancestors(self, syn: str, depth: int = 8) -> List[Tuple[str, int]]:
        out, seen, frontier = [], {syn}, [syn]
        for d in range(1, depth + 1):
            nxt = []
            for s in frontier:
                for h in self.related(s, "hyper") + self.related(s, "instance"):
                    if h not in seen:
                        seen.add(h)
                        out.append((h, d))
                        nxt.append(h)
            frontier = nxt
            if not frontier:
                break
        return out

    def words_of(self, syn: str, limit: int = 8) -> List[str]:
        return [r[0] for r in self.db.execute("SELECT lemma FROM word WHERE synset=? LIMIT ?", (syn, limit))]

    # ─── выбор значения ───
    def choose(self, word: str, context: Set[str] = frozenset(), pos: Optional[str] = None) -> Optional[str]:
        """Самое вероятное значение слова для Эхо. context — что она уже знает рядом (леммы)."""
        cands = self.senses(word)
        if pos:
            cands = [s for s in cands if self.pos(s).startswith(pos)] or cands
        if not cands:
            return None
        ctx = {key(c) for c in context if c}
        best, best_score = None, None
        for s in cands:
            t = self.title(s)
            score = 0.0
            if clean(t) == key(word) and "," not in t and "(" not in t:
                score += 1.0                                      # смысл, названный самим словом
            if STOP_SENSE.search(t):
                score -= 2.0                                      # технические и переносные значения — реже
            anc = self.ancestors(s)
            for a, d in anc:
                at = clean(self.title(a))
                score += TODDLER_WORLD.get(at, 0) / d
                if at in ctx or any(w in ctx for w in at.split()):
                    score += 3.0 / d                              # совпало с тем, что Эхо уже знает
            for w in re.findall(r"[а-яё]+", t.lower()):
                if key(w) in ctx and key(w) != key(word):
                    score += 2.0                                  # «ХВОСТ ЖИВОТНОГО» при разговоре о животных
                if len(w) > 4 and key(w) != key(word) and any(k.startswith(key(w)[:5]) for k in TODDLER_KEYS):
                    score += 2.0                                  # «крыло птицы, животного», «лапа животного»
            m = re.search(r"\bпо (\w+)", t)
            if m and m.group(1) in PHYSICAL:
                score += PHYSICAL[m.group(1)]                     # «горячий по температуре» — ощутимое, детское
            if any(clean(self.title(a)) in ABSTRACT for a, _ in anc):
                score -= 2.0                                      # отвлечённые значения («перо» как писательство)
            if self.related(s, "anto"):
                score += 1.0                                      # у основного значения признака обычно есть пара
            if best_score is None or score > best_score:
                best, best_score = s, score
        return best

    # ─── что Эхо может взять себе ───
    def facts(self, word: str, context: Set[str] = frozenset()) -> List[Tuple[str, str, str]]:
        """Ближайшие связи выбранного значения в виде фактов Эхо (кто, отношение, что)."""
        syn = self.choose(word, context, pos="N")
        if not syn or not self.pos(syn).startswith("N"):
            return []          # пока только существительные: у признаков и действий значения ещё выбираются плохо
        w = key(word)
        out: List[Tuple[str, str, str]] = []
        pos = self.pos(syn)
        for h in self.related(syn, "hyper")[:2] + self.related(syn, "instance")[:1]:
            t = clean(self.title(h))
            if t and t != w and len(t.split()) <= 3:
                if t.startswith(("часть ", "части ")) and len(t.split()) >= 2:
                    out.append((word, "PART_OF", t.split()[1]))     # «часть тела» — часть чего, а не род
                else:
                    out.append((word, "IS_A", t))
        for h in self.related(syn, "part")[:2]:
            t = clean(self.title(h))
            if t and t != w:
                out.append((word, "PART_OF", t.split()[0]))      # «лицо человека» → часть лица
        for h in self.related(syn, "anto")[:2]:
            t = clean(self.title(h))
            if t and t != w and " " not in t:
                out.append((word, "OPPOSITE", t))
        for h in self.related(syn, "cause")[:2]:
            t = clean(self.title(h))
            if t and t != w:
                out.append((word, "CAUSES", t))
        syns = [x for x in self.words_of(syn, 12) if " " not in x and key(x) != key(word)]
        for x in syns[:3]:
            out.append((word, "MEANS", x))
        return out

    def chain(self, word: str, context: Set[str] = frozenset()) -> List[str]:
        """Родословная смысла: «кит» → морское млекопитающее → млекопитающее → животное → …"""
        syn = self.choose(word, context, pos="N")
        if not syn or not self.pos(syn).startswith("N"):
            return []
        return [clean(self.title(a)) for a, _ in self.ancestors(syn)]
