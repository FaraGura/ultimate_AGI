"""Вопросы о мире в числах: «За сколько секунд упадёт камень с 10 метров на Марсе?»

Разбор вопроса → известные величины (в СИ) и искомая → вывод по законам (memory/laws.py) →
ответ с объяснением, из каких законов он получен. Ответ Эхо не помнит — она его выводит,
поэтому то же самое работает для любой планеты, о которой ей скажут массу и радиус.
"""
import math
import re
from typing import Dict, Optional, Tuple

from memory.laws import Laws

NUM = r"(\d+(?:[.,]\d+)?(?:\s*(?:[eе]|[x×*·]\s*10\s*\^?|на\s+10\s+в\s+степени\s*)\s*[-−]?\d+)?)"

UNITS = [  # (шаблон, величина, множитель в СИ)
    (r"масс(?:ы|) земл\w*", "mass", 5.972e24),
    (r"радиус(?:ов|а|) земл\w*", "length", 6.371e6),
    (r"(?:км/ч|километр\w* в час)", "speed", 1 / 3.6),
    (r"(?:м/с|метр\w* в секунду)", "speed", 1.0),
    (r"(?:км|километр\w*)", "length", 1000.0),
    (r"(?:см|сантиметр\w*)", "length", 0.01),
    (r"(?:м|метр\w*)", "length", 1.0),
    (r"(?:кг|килограмм\w*)", "mass", 1.0),
    (r"(?:т|тонн\w*)", "mass", 1000.0),
    (r"(?:г|грамм\w*)", "mass", 0.001),
    (r"(?:сек|с|секунд\w*)", "time", 1.0),
    (r"(?:мин|минут\w*)", "time", 60.0),
    (r"(?:ч|час\w*)", "time", 3600.0),
    (r"(?:°|градус\w*)", "angle", math.pi / 180),
]

# искомое: (шаблон вопроса, переменная)
WANT = [
    (r"(втор\w+ космическ|скорост\w* убегани|улетет\w* с планет|покинуть планет)", "v2"),
    (r"(перв\w+ космическ|облет\w*|на орбит)", "v1"),
    (r"(ускорени\w* свободного падения|с каким ускорением|сила тяжести на)", "g"),
    (r"(плотност)", "rho"),
    (r"(сколько (?:будет )?вес|какой вес|вес\w* \w+ на)", "P"),
    (r"(как далеко|на какое расстояние|дальност|далеко улетит)", "L"),
    (r"(как высоко|на какую высоту|наибольш\w+ высот)", "H"),
    (r"(с какой скоростью|какую скорость|какая скорость).*(упад|удари|приземл|долетит)", "v"),
    (r"(за сколько|сколько времени|сколько секунд|как долго|как быстро).*(упад|долетит|приземл)", "t"),
    (r"(сколько времени|сколько секунд|как долго).*(летет|полёт|полет)", "T"),
]


def _num(s: str) -> float:
    s = s.replace(",", ".").replace("−", "-").replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)(?:(?:[eе]|[x×*·]10\^?|на10встепени)(-?\d+))?$", s)
    if not m:
        return float(s)
    base = float(m.group(1))
    return base * (10 ** int(m.group(2))) if m.group(2) else base


class Physics:
    def __init__(self, db=None):
        self.laws = Laws()
        self.db = db
        if db is not None:          # планеты, о которых рассказали (не основа мира, а выученное)
            db.execute("CREATE TABLE IF NOT EXISTS learned_bodies (name TEXT PRIMARY KEY, M REAL, R REAL, said TEXT)")
            for name, M, R in db.fetchall("SELECT name, M, R FROM learned_bodies"):
                self.laws.bodies.setdefault(name, {"M": M, "R": R})

    BODY_RE = re.compile(r"(?:у\s+)?(?:планет\w*|спутник\w*|звезд\w*)\s+«?([А-ЯЁA-Z][\w-]*)»?", re.UNICODE)

    def learn_body(self, text: str) -> Optional[str]:
        """«У планеты Кеплер масса 3 массы Земли и радиус 9000 км» — запомнить планету, чтобы считать для неё."""
        if "?" in text:
            return None
        m = self.BODY_RE.search(text)
        if not m:
            return None
        name = m.group(1).lower()
        t = text.lower()
        got = {}
        for mm in re.finditer(NUM + r"\s*(" + "|".join(p for p, _, _ in UNITS) + r")(?![а-я])", t):
            value = _num(mm.group(1))
            for p, dim, k in UNITS:
                if re.fullmatch(p, mm.group(2)):
                    before = t[max(0, mm.start() - 25):mm.start()]
                    if dim == "mass" and "масс" in before:
                        got["M"] = value * k
                    elif dim == "length" and "радиус" in before:
                        got["R"] = value * k
                    elif dim == "length" and "диаметр" in before:
                        got["R"] = value * k / 2
                    break
        if "M" not in got and "R" not in got:
            return None
        old = self.laws.bodies.get(name, {})
        body = {"M": got.get("M", old.get("M")), "R": got.get("R", old.get("R"))}
        self.laws.bodies[name] = body
        if self.db is not None:
            self.db.execute("INSERT OR REPLACE INTO learned_bodies (name, M, R, said) VALUES (?,?,?,?)",
                            (name, body["M"], body["R"], text))
        if body["M"] and body["R"]:
            g, _ = self.laws.derive({"M": body["M"], "R": body["R"]}, "g")
            return (f"Запомнила планету {name.capitalize()}. Сразу прикинула: падать там будет с ускорением "
                    f"{self._fmt(g)} м/с² — это {self._fmt(g / 9.81)} от земного.")
        return f"Запомнила про {name.capitalize()}. Скажи ещё {'радиус' if not body['R'] else 'массу'} — и я смогу считать для неё."

    def looks_like(self, text: str) -> bool:
        t = text.lower()
        if "?" not in t and not re.match(r"^\s*(за сколько|как|с какой|сколько|какая|какое|какой)", t):
            return False
        return any(re.search(p, t) for p, _ in WANT)

    def parse(self, text: str) -> Tuple[Dict[str, float], Optional[str], Optional[str]]:
        t = text.lower().replace("ё", "е")
        known: Dict[str, float] = {}
        body = None
        for name, d in self.laws.bodies.items():
            stem = name[:-1] if name.endswith(("а", "я", "е")) else name
            for m in re.finditer(rf"\b{stem}\w*", t):
                if re.search(r"(масс|радиус)\w*\s*$", t[max(0, m.start() - 12):m.start()]):
                    continue          # «2 массы Земли» — это мера, а не место
                body = name
                known["M"], known["R"] = d["M"], d["R"]
                break
            if body:
                break
        for m in re.finditer(NUM + r"\s*(" + "|".join(p for p, _, _ in UNITS) + r")(?![а-я])", t):
            value = _num(m.group(1))
            unit = m.group(2)
            for p, dim, k in UNITS:
                if re.fullmatch(p, unit):
                    value *= k
                    break
            else:
                continue
            before = t[max(0, m.start() - 40):m.start()]
            role = self._role(dim, before)
            if role:
                known[role] = value
                if role in ("M", "R") and body:
                    body = None       # своя планета с заданной массой и радиусом
        want = next((v for p, v in WANT if re.search(p, t)), None)
        if want in ("L", "H", "T") and "v0" in known and "ang" not in known:
            known["ang"] = math.radians(45)          # «бросить со скоростью…» без угла — под 45°
        return known, want, body

    @staticmethod
    def _role(dim: str, before: str) -> Optional[str]:
        planet = bool(re.search(r"(планет|звезд|спутник|астероид|земл|марс|луна|луны)\w*[^,.]{0,25}$", before))
        if dim == "mass":
            return "M" if planet and re.search(r"масс\w*\s*$", before) else "m"
        if dim == "length":
            if re.search(r"радиус\w*\s*$", before):
                return "R"
            if re.search(r"(диаметр\w*)\s*$", before):
                return "D"
            return "h"
        if dim == "speed":
            return "v0"
        if dim == "angle":
            return "ang"
        if dim == "time":
            return "t"
        return None

    def answer(self, text: str) -> Optional[str]:
        if not self.looks_like(text):
            return None
        known, want, body = self.parse(text)
        if "D" in known:
            known["R"] = known.pop("D") / 2
        if not want:
            return None
        assumed = False
        if ("M" not in known or "R" not in known) and "g" not in known and want not in ("rho",):
            e = self.laws.bodies["земля"]          # планета не названа — считаю, что речь о Земле
            known.setdefault("M", e["M"])
            known.setdefault("R", e["R"])
            body, assumed = "земля", True
        value, steps = self.laws.derive(known, want)
        if value is None:
            missing = self._missing(known, want)
            return f"Не хватает данных: {missing}. Скажи — и я посчитаю." if missing else None
        said = self._say(want, value)
        if assumed:
            out = f"Если на Земле, то {said[0].lower() + said[1:]}."
        elif body:
            sep = ", " if said.startswith("Чтобы") else " "
            out = f"На {self._loct(body)}{sep}{said[0].lower() + said[1:]}."
        elif "M" in known and "R" in known:
            out = f"На такой планете {said[0].lower() + said[1:]}."
        else:
            out = said + "."
        if steps:
            how = "; ".join(re.split(r"[:;]", s["ru"])[0] for s in steps)
            out += f" Вывела из законов: {how}."
        if want in ("t", "v") and "m" in known:
            out += " Масса самого предмета тут не важна — без воздуха всё падает одинаково."
        return out

    def _missing(self, known, want) -> str:
        need = []
        if "M" not in known:
            need.append("масса планеты")
        if "R" not in known:
            need.append("её радиус")
        if want in ("t", "v") and "h" not in known:
            need.append("высота")
        if want in ("L", "H", "T") and "v0" not in known:
            need.append("скорость броска")
        if want == "P" and "m" not in known:
            need.append("масса предмета")
        return ", ".join(need)

    @staticmethod
    def _loct(body: str) -> str:
        known = {"земля": "Земле", "луна": "Луне", "марс": "Марсе", "венера": "Венере", "меркурий": "Меркурии",
                 "юпитер": "Юпитере", "сатурн": "Сатурне", "уран": "Уране", "нептун": "Нептуне",
                 "солнце": "Солнце"}
        if body in known:
            return known[body]
        try:
            import pymorphy3
            p = pymorphy3.MorphAnalyzer().parse(body)[0].inflect({"loct"})
            if p:
                return p.word.capitalize()
        except Exception:
            pass
        return body.capitalize()

    @staticmethod
    def _fmt(x: float) -> str:
        if x >= 100:
            s = f"{x:,.0f}".replace(",", " ")
        elif x >= 10:
            s = f"{x:.1f}"
        else:
            s = f"{x:.2f}"
        return s.replace(".", ",")

    def _say(self, want: str, v: float) -> str:
        f = self._fmt
        if want == "t":
            return f"Упадёт примерно за {f(v)} с"
        if want == "T":
            return f"Пролетит примерно {f(v)} с"
        if want == "v":
            return f"Ударится о землю на скорости около {f(v)} м/с ({f(v * 3.6)} км/ч)"
        if want == "L":
            return f"Улетит примерно на {f(v)} м"
        if want == "H":
            return f"Поднимется примерно на {f(v)} м"
        if want == "g":
            return f"Ускорение свободного падения — около {f(v)} м/с² ({f(v / 9.81)} от земного)"
        if want == "v1":
            return f"Чтобы облетать планету, нужна скорость около {f(v / 1000)} км/с"
        if want == "v2":
            return f"Чтобы улететь насовсем, нужна скорость около {f(v / 1000)} км/с"
        if want == "rho":
            return f"Средняя плотность — около {f(v)} кг/м³"
        if want == "P":
            return f"Вес — около {f(v)} Н (как {f(v / 9.81)} кг на Земле)"
        return f"{want} ≈ {f(v)}"
