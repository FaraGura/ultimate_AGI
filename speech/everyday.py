"""Повседневное понимание трёхлетки: время по порядку, чувства в ситуациях, своё тело.

Всё знание — в data/core/everyday.json (основа мира), здесь только механизм:
  * время: шкалы «позавчера → вчера → сегодня → завтра», «утро → день → вечер → ночь»…
    «Что было раньше: вчера или сегодня?» — сравнение мест на шкале;
  * чувства: признаки («плачет») и события («подарили», «потерял») ведут к чувству;
    «Если человек плачет, ему весело или грустно?», «Мне подарили щенка. Я рад?»;
  * тело: у Эхо его нет — она честно отвечает, чем «видит» и «слышит» вместо глаз и ушей.
"""
import json
import os
import re
from typing import Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(ROOT, "data", "core", "everyday.json")


class Everyday:
    def __init__(self, morph):
        self.morph = morph
        with open(PATH, encoding="utf8") as f:
            d = json.load(f)
        self.scales: List[List[str]] = d["time_scales"]
        self.feelings: Dict[str, dict] = d["feelings"]
        self.body = d["self_body"]
        self.skills = d.get("self_skills", [])
        self.limits = d.get("self_limits", [])
        self.can_verbs = set(d.get("self_can_verbs", []))
        self.body_verbs = set(d.get("body_verbs", []))
        self.who_can = None          # verb → кто это умеет (подключает ядро, из графа знаний)
        self.last_event: Optional[Tuple[str, str]] = None   # (чувство, событие) — что недавно случилось с собеседником

    def _lem(self, w: str) -> str:
        return self.morph.parse(w.lower())[0].normal_form

    def _lems(self, text: str) -> List[str]:
        out = []
        for w in re.findall(r"[а-яё]+", text.lower()):
            ps = self.morph.parse(w)[:3]
            out.extend({p.normal_form for p in ps})
            out.append(w)
        return out

    # ─── время ───
    def _place(self, word: str) -> Optional[Tuple[int, int]]:
        cands = {word.lower(), self._lem(word)}
        for si, sc in enumerate(self.scales):
            for i, x in enumerate(sc):
                if x in cands:
                    return si, i
        return None

    def clock_answer(self, text: str) -> Optional[str]:
        """«Какой сегодня день?», «Который час?» — у меня нет глаз, но есть часы компьютера."""
        import datetime
        t = text.lower().strip(" ?!.")
        now = datetime.datetime.now()
        days = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
        months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
                  "октября", "ноября", "декабря"]
        seasons = {12: "зима", 1: "зима", 2: "зима", 3: "весна", 4: "весна", 5: "весна", 6: "лето", 7: "лето",
                   8: "лето", 9: "осень", 10: "осень", 11: "осень"}
        if re.fullmatch(r"(а\s+)?(какой\s+сегодня\s+день(\s+недели)?|какое\s+сегодня\s+число|какой\s+день\s+сегодня|"
                        r"какое\s+число\s+сегодня)", t):
            return f"Сегодня {days[now.weekday()]}, {now.day} {months[now.month - 1]}. Так говорят часы моего компьютера."
        if re.fullmatch(r"(а\s+)?(который\s+час|сколько\s+времени|сколько\s+сейчас\s+времени)", t):
            part = "ночь" if now.hour < 5 else "утро" if now.hour < 12 else "день" if now.hour < 17 else \
                "вечер" if now.hour < 23 else "ночь"
            return f"Сейчас {now.hour}:{now.minute:02d} — {part}."
        if re.fullmatch(r"(а\s+)?(какое\s+сейчас\s+время\s+года|какое\s+время\s+года(\s+сейчас)?)", t):
            return f"Сейчас {seasons[now.month]}."
        return None

    def time_answer(self, text: str) -> Optional[str]:
        t = text.lower()
        m = re.search(r"что\s+(?:было|будет|бывает|наступает|идёт|идет)?\s*(раньше|позже|потом|сначала|первым)", t)
        if not m:
            return None
        words = re.findall(r"[а-яё]+", t)
        hits = [(w, self._place(w)) for w in words]
        hits = [(w, p) for w, p in hits if p]
        if len(hits) < 2 or hits[0][1][0] != hits[1][1][0]:
            return None
        (a, pa), (b, pb) = hits[0], hits[1]
        early = m.group(1) in ("раньше", "сначала", "первым")
        first, second = (a, b) if pa[1] < pb[1] else (b, a)
        base = lambda w: self.scales[pa[0]][self._place(w)[1]]
        x, y = (base(first), base(second)) if early else (base(second), base(first))
        word = "раньше" if early else "позже"
        return f"{x.capitalize()} {word}, чем {y}."

    # ─── чувства ───
    def feeling_of(self, text: str) -> Optional[str]:
        lems = set(self._lems(text))
        for name, f in self.feelings.items():
            if lems & set(f["signs"]):
                return name
        for name, f in self.feelings.items():
            if lems & set(f["events"]):
                return name
        return None

    def feeling_answer(self, text: str) -> Optional[str]:
        t = text.lower()
        # «Если человек плачет, ему весело или грустно?»
        m = re.search(r"(\w+)\s+или\s+(\w+)\s*\?", t)
        if m and "?" in text:
            options = [m.group(1), m.group(2)]
            name = self.feeling_of(t.split(",")[0] if "," in t else t)
            if name:
                words = set(self.feelings[name]["words"])
                for o in options:
                    if o in words or self._lem(o) in words:
                        sign = next((s for s in self.feelings[name]["signs"] if s in set(self._lems(t))), None)
                        why = f": когда {self._3sg(sign)}, обычно {self._adv(name)}" if sign else ""
                        return f"{o.capitalize()}{why}."
        # «Как ты думаешь, я рад?» после «Мне подарили щенка»
        m = re.search(r"\b(я|он|она|мне|ему|ей)\b.*\b(рад|рада|радуюсь|грустно|весело|расстроен|расстроена|боюсь|счастлив|счастлива)\b", t)
        if m and "?" in text and self.last_event:
            name, event = self.last_event
            asked = m.group(2)
            target = next((n for n, f in self.feelings.items() if asked in f["words"] or self._lem(asked) in f["words"]), None)
            if target == name:
                return f"Думаю, да: когда {event}, обычно {self._adv(name)}."
            if target:
                return f"Думаю, нет: когда {event}, обычно {self._adv(name)}, а не {self._adv(target)}."
        return None

    def notice_event(self, text: str) -> None:
        """Запомнить, что случилось с собеседником, — чтобы потом понять его чувство."""
        if "?" in text:
            return
        name = None
        lems = set(self._lems(text))
        for n, f in self.feelings.items():
            if lems & set(f["events"]):
                name = n
                break
        if name:
            ev = re.sub(r"[.!]+$", "", text.strip()).lower()
            for a, b in ((r"\bмне\b", "тебе"), (r"\bя\b", "ты"), (r"\bменя\b", "тебя"), (r"\bмой\b", "твой"),
                         (r"\bмоя\b", "твоя"), (r"\bмоё\b", "твоё"), (r"\bмои\b", "твои"), (r"\bмою\b", "твою")):
                ev = re.sub(a, b, ev)
            self.last_event = (name, ev)

    @staticmethod
    def _adv(name: str) -> str:
        return {"радость": "радостно", "грусть": "грустно", "страх": "страшно", "злость": "злятся",
                "удивление": "удивляются"}.get(name, name)

    def _3sg(self, verb: str) -> str:
        p = self.morph.parse(verb)[0]
        f = p.inflect({"pres", "3per", "sing"})
        return f"человек {f.word}" if f else verb

    # ─── тело ───
    def body_answer(self, text: str) -> Optional[str]:
        t = text.lower()
        if not re.search(r"\b(у тебя|твой|твоя|твои|твоё|твое|покажи|потрогай|подними|открой|закрой|почеши)\b", t):
            return None
        lems = set(self._lems(t))
        part = next((p for p in self.body["parts"] if p in lems), None)
        if not part or self.body.get("has_body", False):
            return None
        instead = self.body["instead"].get(part)
        tail = f" Вместо этого {instead}." if instead else ""
        listed = [part] + [x for x in ("рука", "нога") if x != part]
        names = ", ".join("ни " + self._gen(x) for x in listed)
        return f"У меня нет тела — {names}. Я живу в компьютере.{tail}"

    PAIRED = {"рука", "нога", "глаз", "ухо", "зуб", "палец", "колено", "плечо", "волосы"}

    def _gen(self, lemma: str) -> str:
        p = self.morph.parse(lemma)[0]
        f = p.inflect({"gent", "plur" if lemma in self.PAIRED else "sing"})
        return f.word if f else lemma

    def self_answer(self, text: str, unknown_words: List[str] = ()) -> Optional[str]:
        t = text.lower().strip(" ?!.")
        if re.fullmatch(r"(а\s+)?(что ты умеешь|что ты можешь|что ты умеешь делать|что ты можешь делать)", t):
            return "Я умею: " + "; ".join(self.skills) + "."
        if re.fullmatch(r"(а\s+)?(чего ты не знаешь|что ты не знаешь|чего ты не умеешь|что ты не умеешь)", t):
            out = "Я не знаю очень многого — я только начинаю: " + "; ".join(self.limits[:3]) + "."
            if unknown_words:
                out += " А из слов, о которых меня спрашивали, я пока не знаю: " + ", ".join(unknown_words[:5]) + "."
            return out
        m = re.fullmatch(r"(?:а\s+)?ты\s+(?:умеешь|можешь)\s+(\w+)(.*)", t)
        if m:
            verb = self._lem(m.group(1))
            rest = m.group(2).strip()
            what = (m.group(1) + (" " + rest if rest else "")).strip()
            if verb in self.can_verbs:
                return f"Да, я умею {what}."
            if verb in self.body_verbs:
                others = []
                if self.who_can:
                    try:
                        others = [x for x in self.who_can(verb) if x][:3]
                    except Exception:
                        others = []
                out = f"Нет, {what} я не умею — у меня нет тела, я живу в компьютере."
                if others:
                    out += f" А вот {(', '.join(others[:-1]) + ' и ' + others[-1]) if len(others) > 1 else others[0]} {'умеет' if len(others) == 1 else 'умеют'} {what}."
                return out
            return f"Не знаю, никогда не пробовала {what}. А ты умеешь?"
        return None

    def answer(self, text: str) -> Optional[str]:
        return self.clock_answer(text) or self.body_answer(text) or self.time_answer(text) or self.feeling_answer(text) or self.self_answer(text)
