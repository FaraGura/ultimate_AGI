"""Текущее состояние мира: где что лежит СЕЙЧАС и кто что об этом знает.

Отдельно от вечных знаний. «Рыбы живут в воде» — знание о мире (граф). «Кукла лежит на столе» —
состояние, которое меняется: «я переложил куклу под кровать» — и кукла уже под кроватью.

Каждое перемещение видят те, кто рядом. Кто ушёл — не видит, и в голове у него остаётся старое
место. Отсюда понимание ложного убеждения (тест Салли — Энн): «Маша положила мяч в корзину и
ушла, Петя переложил мяч в коробку. Где Маша будет искать мяч?» — в корзине: она не видела.

Фразы разбираются по синтаксическому дереву (speech/syntax.py): кто (nsubj) что (obj) куда (obl + предлог).
"""
import time
from typing import Dict, List, Optional, Set, Tuple

from speech import syntax

PUT = {"положить", "класть", "поставить", "ставить", "переложить", "перекладывать", "спрятать", "прятать",
       "бросить", "повесить", "убрать", "засунуть", "перенести", "отнести", "переставить", "уложить",
       "посадить", "закинуть", "кинуть", "опустить", "налить", "насыпать", "перепрятать"}
TAKE = {"взять", "забрать", "достать", "вынуть", "унести", "схватить"}
STAY = {"лежать", "стоять", "висеть", "сидеть", "находиться", "валяться", "храниться", "спать"}
LEAVE = {"уйти", "выйти", "уехать", "убежать", "улететь", "уходить", "выходить"}
COME = {"вернуться", "прийти", "зайти", "войти", "приехать", "прибежать", "возвращаться"}
PREP = {"в": "в", "во": "в", "на": "на", "под": "под", "за": "за", "над": "над", "у": "у", "возле": "возле",
        "около": "около", "рядом": "рядом с", "между": "между"}
SELF_WORDS = {"я", "мы"}


class WorldState:
    def __init__(self, morph):
        self.morph = morph
        self.where: Dict[str, Tuple[str, str]] = {}          # предмет → (предлог, место)
        self.belief: Dict[str, Dict[str, Tuple[str, str]]] = {}  # кто → предмет → (предлог, место), что видел
        self.present: Set[str] = {"я", "эхо"}
        self.holder: Dict[str, str] = {}                       # предмет → у кого в руках
        self.log: List[Tuple[float, str]] = []

    # ─── слова ───
    def _lemma(self, w: str, pos=("NOUN",)) -> str:
        ps = self.morph.parse(w.lower())
        for p in ps:
            if p.tag.POS in pos:
                return p.normal_form
        return ps[0].normal_form

    def _is_name(self, tok_text: str) -> bool:
        return tok_text[:1].isupper() and any("Name" in p.tag for p in self.morph.parse(tok_text)[:3])

    def _agent(self, tok) -> str:
        w = tok.text.lower()
        if w in SELF_WORDS:
            return "я"
        return self._lemma(tok.text, ("NOUN",)).capitalize() if self._is_name(tok.text) else self._lemma(tok.text)

    def _place(self, kids, tok) -> Optional[Tuple[str, str]]:
        cases = [k for k in kids.get(tok.id, []) if k.rel == "case"]
        if not cases:
            return None
        prep = PREP.get(cases[0].text.lower())
        if not prep:
            return None
        return prep, self._lemma(tok.text)

    # ─── наблюдение ───
    def _see(self, obj: str, place: Tuple[str, str]):
        self.where[obj] = place
        self.holder.pop(obj, None)
        for who in self.present:
            self.belief.setdefault(who, {})[obj] = place

    def listen(self, text: str) -> Optional[str]:
        if "?" in text:
            return None
        toks = syntax.parse(text)
        if not toks:
            return None
        kids: Dict[int, list] = {}
        for t in toks:
            kids.setdefault(t.head, []).append(t)
        roots = kids.get(0, [])
        if len(roots) != 1:
            return None
        verb = roots[0]
        lem = self._lemma(verb.text, ("VERB", "INFN"))
        subj = next((k for k in kids.get(verb.id, []) if k.rel in ("nsubj", "nsubj:pass")), None)
        agent = self._agent(subj) if subj is not None else None
        if lem in LEAVE and agent:
            self.present.discard(agent)
            self.log.append((time.time(), f"{agent} ушёл"))
            return f"Поняла: {agent} ушла." if self._femn(agent) else f"Поняла: {agent} ушёл."
        if lem in COME and agent:
            self.present.add(agent)
            return f"Поняла: {agent} снова здесь."
        objs = [k for k in kids.get(verb.id, []) if k.rel == "obj"]
        places = [(k, self._place(kids, k)) for k in kids.get(verb.id, []) if k.rel == "obl"]
        places = [p for p in places if p[1]]
        if lem in PUT and objs and places:
            obj = self._lemma(objs[0].text)
            place = places[0][1]
            if agent:
                self.present.add(agent)       # кто кладёт — тот рядом и видит
            self._see(obj, place)
            return f"Поняла: {obj} теперь {place[0]} {self._loc(place[1], place[0])}."
        if lem in TAKE and objs and agent:
            obj = self._lemma(objs[0].text)
            self.holder[obj] = agent
            self.where.pop(obj, None)
            return f"Поняла: {obj} теперь у {'тебя' if agent == 'я' else self._gen(agent)}."
        if lem in STAY and subj is not None and places:
            obj = self._lemma(subj.text)
            if self._is_name(subj.text) or obj in SELF_WORDS:
                return None
            self._see(obj, places[0][1])
            place = places[0][1]
            return f"Поняла: {obj} {place[0]} {self._loc(place[1], place[0])}."
        return None

    # ─── вопросы ───
    def answer(self, text: str) -> Optional[str]:
        if "?" not in text:
            return None
        toks = syntax.parse(text)
        low = text.lower()
        if not toks or not ("где" in low.split() or low.startswith("где") or "что лежит" in low or "что стоит" in low):
            return None
        kids: Dict[int, list] = {}
        for t in toks:
            kids.setdefault(t.head, []).append(t)
        # «Где Маша будет искать мяч?» / «Где Маша думает, что мяч?»
        names = [t for t in toks if self._is_name(t.text)]
        nouns = [t for t in toks if not self._is_name(t.text) and self.morph.parse(t.text)[0].tag.POS == "NOUN"]
        if names and nouns and any(w in low for w in ("искать", "думает", "будет искать", "поищет", "станет искать")):
            who = self._lemma(names[0].text).capitalize()
            obj = self._lemma(nouns[0].text)
            seen = self.belief.get(who, {}).get(obj)
            if seen:
                real = self.where.get(obj)
                why = ""
                if real and real != seen:
                    why = " — она не видела, что его переложили" if self._femn(who) else \
                        " — он не видел, что его переложили"
                return f"{who} будет искать {self._acc(obj)} {seen[0]} {self._loc(seen[1], seen[0])}{why}."
            return None
        if "что лежит" in low or "что стоит" in low:
            place_tok = next((t for t in toks if t.rel == "obl"), None)
            if place_tok is None:
                return None
            pl = self._place(kids, place_tok)
            things = [o for o, p in self.where.items() if p == pl]
            if things:
                return f"{pl[0].capitalize()} {self._loc(pl[1], pl[0])} — {', '.join(things)}."
            return None
        if nouns:
            obj = self._lemma(nouns[0].text)
            if obj in self.holder:
                h = self.holder[obj]
                return f"{obj.capitalize()} у {'тебя' if h == 'я' else self._gen(h)}."
            if obj in self.where:
                pl = self.where[obj]
                return f"{obj.capitalize()} {pl[0]} {self._loc(pl[1], pl[0])}."
        return None

    # ─── формы ───
    def _loc(self, lemma: str, prep: str) -> str:
        case = {"в": "loct", "на": "loct", "под": "ablt", "за": "ablt", "над": "ablt", "у": "gent",
                "возле": "gent", "около": "gent", "рядом с": "ablt", "между": "ablt"}.get(prep, "loct")
        p = self.morph.parse(lemma)[0]
        f = p.inflect({case, "loc2"} if case == "loct" and "Loc2" in str(p.tag) else {case})
        return f.word if f else lemma

    def _acc(self, lemma: str) -> str:
        f = self.morph.parse(lemma)[0].inflect({"accs"})
        return f.word if f else lemma

    def _gen(self, name: str) -> str:
        f = self.morph.parse(name.lower())[0].inflect({"gent"})
        return f.word.capitalize() if f and name[:1].isupper() else (f.word if f else name)

    def _femn(self, name: str) -> bool:
        p = self.morph.parse(name.lower())[0]
        return "femn" in p.tag
