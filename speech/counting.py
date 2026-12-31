"""Счёт: числа словами, «сколько будет», «что больше», и счёт предметов в рассказе.

Трёхлетка считает до трёх-пяти, понимает «больше / меньше» и «было — съел — осталось».
Здесь это сделано общим механизмом, а не набором ответов:
  * числительные в любой форме («трёх», «двумя», «одно», «пару») → число, через морфологию;
  * действия — законы: «плюс / ещё дали» прибавляет, «минус / съел / отдал» отнимает;
  * в рассказе Эхо ведёт счёт у кого сколько чего («было три яблока» → «съел одно» → осталось два).
"""
import re
from typing import Dict, List, Optional, Tuple

UNITS = {"ноль": 0, "нуль": 0, "один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3, "четыре": 4,
         "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
         "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
         "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19, "двадцать": 20, "тридцать": 30,
         "сорок": 40, "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
         "сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500, "шестьсот": 600,
         "семьсот": 700, "восемьсот": 800, "девятьсот": 900, "тысяча": 1000, "пара": 2}
WORDS = {1: "один", 2: "два", 3: "три", 4: "четыре", 5: "пять", 6: "шесть", 7: "семь", 8: "восемь",
         9: "девять", 10: "десять"}

PLUS = {"плюс", "прибавить", "добавить", "сложить"}
MINUS = {"минус", "отнять", "вычесть"}
TIMES = {"умножить", "помножить"}
DIVIDE = {"разделить", "поделить"}
GAIN = {"дать", "подарить", "купить", "найти", "принести", "сорвать", "получить", "собрать", "поймать",
        "добавить", "положить", "прибавиться", "прийти", "прилететь"}
LOSS = {"съесть", "отдать", "потерять", "выбросить", "разбить", "уронить", "подарить_от", "продать", "сломать",
        "улететь", "убежать", "уйти", "выпить", "лопнуть", "забрать", "взять_у"}


class Counting:
    def __init__(self, morph):
        self.morph = morph
        self.stock: Dict[Tuple[str, str], int] = {}     # (у кого, чего) → сколько
        self.last_obj: Optional[str] = None

    # ─── числа ───
    def number(self, word: str) -> Optional[int]:
        w = word.lower().strip(".,!?")
        if w.isdigit():
            return int(w)
        if w in UNITS:
            return UNITS[w]
        for p in self.morph.parse(w)[:3]:
            if p.normal_form in UNITS and (p.tag.POS in ("NUMR", "ADJF", "NOUN") or "Anum" in p.tag):
                return UNITS[p.normal_form]
        return None

    def numbers(self, text: str) -> List[Tuple[int, int, int]]:
        """[(значение, позиция первого слова, позиция последнего слова)] — «двадцать пять» = 25."""
        words = re.findall(r"[а-яёa-z0-9]+", text.lower())
        out, i = [], 0
        while i < len(words):
            n = self.number(words[i])
            if n is None:
                i += 1
                continue
            j = i
            total = n
            while j + 1 < len(words):
                m = self.number(words[j + 1])
                if m is None or m >= total or (total % 10 != 0 and total < 100) or m == 0:
                    break
                total += m
                j += 1
            out.append((total, i, j))
            i = j + 1
        return out

    @staticmethod
    def say(n: int) -> str:
        return WORDS.get(n, str(n))

    def _lemma(self, w: str) -> str:
        return self.morph.parse(w)[0].normal_form

    def _noun_after(self, words: List[str], k: int) -> Optional[str]:
        for w in words[k:k + 4]:
            for p in self.morph.parse(w)[:2]:
                if p.tag.POS == "NOUN":
                    return p.normal_form
        return None

    def _gen1(self, lemma: str) -> str:
        f = self.morph.parse(lemma)[0].inflect({"gent", "sing"})
        return f.word if f else lemma

    def _plural_gen(self, lemma: str, n: int) -> str:
        p = self.morph.parse(lemma)[0]
        f = p.make_agree_with_number(n)
        return f.word if f else lemma

    # ─── вопросы ───
    def answer(self, text: str, who: str = "собеседник") -> Optional[str]:
        t = text.lower().replace("ё", "е")
        words = re.findall(r"[а-яa-z0-9]+", t)
        nums = self.numbers(t)
        # «Что больше: три или пять?»
        m = re.search(r"\bчто\s+(больше|меньше)\b", t)
        if m and len(nums) == 2:
            a, b = nums[0][0], nums[1][0]
            if a == b:
                return f"Они равны: {self.say(a)} и {self.say(b)} — одно и то же."
            big, small = (max(a, b), min(a, b)) if m.group(1) == "больше" else (min(a, b), max(a, b))
            word = "больше" if m.group(1) == "больше" else "меньше"
            return f"{self.say(big).capitalize()} {word}, чем {self.say(small)}."
        # «Сколько будет два плюс один?», «2 + 2»
        if "?" in text or t.startswith("сколько"):
            ops = [(self._lemma(w), w) for w in words]
            for i, (lem, w) in enumerate(ops):
                op = "+" if lem in PLUS or w == "плюс" else "-" if lem in MINUS or w == "минус" else \
                     "*" if lem in TIMES else "/" if lem in DIVIDE else None
                if op and len(nums) >= 2:
                    a, b = nums[0][0], nums[1][0]
                    r = a + b if op == "+" else a - b if op == "-" else a * b if op == "*" else (a / b if b else None)
                    if r is None:
                        return "На ноль делить нельзя."
                    r = int(r) if float(r).is_integer() else round(r, 2)
                    return f"{self.say(a).capitalize()} {self._opword(op)} {self.say(b)} — будет {self.say(r)}."
            sym = re.search(r"(\d+)\s*([+\-*/×:])\s*(\d+)", t)
            if sym:
                a, op, b = int(sym.group(1)), sym.group(2), int(sym.group(3))
                op = {"×": "*", ":": "/"}.get(op, op)
                r = a + b if op == "+" else a - b if op == "-" else a * b if op == "*" else (a / b if b else None)
                if r is None:
                    return "На ноль делить нельзя."
                r = int(r) if float(r).is_integer() else round(r, 2)
                return f"{a} {self._opword(op)} {b} — будет {r}."
            # «Сколько у меня яблок?» — по рассказу
            m = re.search(r"сколько\s+(?:у\s+)?(меня|тебя|нас|него|нее|\w+)?\s*(?:теперь\s+|сейчас\s+|осталось\s+)?(\w+)", t)
            if m:
                obj = self._noun_after(words, words.index("сколько") + 1)
                owner = self._owner(m.group(1), who)
                if obj and (owner, obj) in self.stock:
                    n = self.stock[(owner, obj)]
                    whose = "у тебя" if owner == who else f"у {owner}"
                    if n <= 0:
                        return f"{whose.capitalize()} не осталось ни одного {self._gen1(obj)}."
                    return f"{whose.capitalize()} {self.say(n)} {self._plural_gen(obj, n)}."
        return None

    @staticmethod
    def _opword(op: str) -> str:
        return {"+": "плюс", "-": "минус", "*": "умножить на", "/": "разделить на"}[op]

    @staticmethod
    def _owner(word: Optional[str], who: str) -> str:
        if not word or word in ("меня", "мне", "я", "нас"):
            return who
        if word in ("тебя", "тебе"):
            return "эхо"
        return word

    # ─── рассказ ───
    def listen(self, text: str, who: str = "собеседник") -> Optional[str]:
        """«У меня было три яблока», «Я съел одно», «Мне дали ещё два» — ведёт счёт."""
        if "?" in text:
            return None
        t = text.lower().replace("ё", "е")
        words = re.findall(r"[а-я0-9]+", t)
        nums = self.numbers(t)
        if not nums:
            return None
        n, i, j = nums[0]
        obj = self._noun_after(words, j + 1) or self.last_obj
        if not obj:
            return None
        lemmas = [self._lemma(w) for w in words]
        owner = who if re.search(r"\b(у меня|мне|я)\b", t) else None
        if owner is None:
            return None
        # было / есть / лежит N штук
        if re.search(r"\b(у меня|у меня было|у меня есть)\b", t) and not (set(lemmas) & (GAIN | LOSS)):
            self.stock[(owner, obj)] = n
            self.last_obj = obj
            return f"Поняла: у тебя {self.say(n)} {self._plural_gen(obj, n)}."
        if set(lemmas) & LOSS:
            had = self.stock.get((owner, obj))
            if had is None:
                return None
            left = had - n
            self.stock[(owner, obj)] = max(0, left)
            self.last_obj = obj
            if left < 0:
                return f"Странно: у тебя было только {self.say(had)} {self._plural_gen(obj, had)}."
            return f"Значит, осталось {self.say(left)} {self._plural_gen(obj, left)}." if left else \
                f"Значит, не осталось ни одного {self._gen1(obj)}."
        if set(lemmas) & GAIN:
            had = self.stock.get((owner, obj), 0)
            self.stock[(owner, obj)] = had + n
            self.last_obj = obj
            return f"Теперь у тебя {self.say(had + n)} {self._plural_gen(obj, had + n)}."
        return None
