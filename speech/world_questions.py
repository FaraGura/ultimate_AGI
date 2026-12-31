"""Вопросы о мире с дыркой: где? что делает? чем? чем отличается?

Один принцип для всех: вопрос — это утверждение с дыркой, а ответ ищется в памяти
с наследованием по категориям (если про акулу не сказано, где она живёт, — но акула
рыба, а рыбы живут в воде, — то «в воде», и я говорю, откуда это знаю).

  «Где живёт акула?»                 LOCATED_IN с наследованием (и «жить в воде» из CAN_DO)
  «Что едят зебры?», «Что ест лев?»  CAN_DO «есть траву» → «траву»
  «Чем можно резать хлеб?»           обратный поиск USED_FOR «резать» → нож
  «Чем кит отличается от акулы?»     категории и признаки, которые есть у одного и нет у другого
"""
from typing import List, Optional, Tuple

from echo_core.causal_graph import normalize

def needed(core, noun: str) -> str:
    """нож нужен, ложка нужна, ведро нужно, ножницы нужны."""
    morph = core._get_morph_safe()
    if not morph or " " in noun:
        return "нужен"
    tag = next((p.tag for p in morph.parse(noun) if p.tag.POS == "NOUN"), None)
    if tag is None:
        return "нужен"
    if tag.number == "plur" or "Pltm" in tag:
        return "нужны"
    return {"femn": "нужна", "neut": "нужно"}.get(tag.gender, "нужен")


COMPARE_RELS = ("IS_A", "HAS_PROPERTY", "CAN_DO", "LOCATED_IN", "HAS", "MADE_OF")


class WorldQuestions:
    def __init__(self, sem):
        self.sem = sem
        self.core = sem.core

    @property
    def aw(self):
        return self.core.awareness

    def _note(self, mech: str, claims=None):
        self.core._note(mech, claims or [])

    # ─── с наследованием: [(объект, путь)] ─────────────────────
    def lookup(self, subj: str, rel: str) -> List[Tuple[str, List[str]]]:
        chain = [(subj, [subj])] + self.aw.ancestors(subj)
        out, seen = [], set()
        for node, path in chain:
            denied = {normalize(f["target"]) for f in self.aw._out(subj, "NOT_" + rel)}
            for f in self.aw._out(node, rel):
                o = normalize(f["target"])
                if o not in seen and o not in denied:
                    seen.add(o)
                    out.append((o, path))
            if out:
                break                   # ближайшее знание
        return out

    def _because(self, subj: str, path: List[str], rel: str, obj: str) -> str:
        if len(path) <= 1:
            return ""
        steps = ", ".join(f"{path[i]} — это {path[i + 1]}" for i in range(len(path) - 1))
        return f" Я вывела это сама: {steps}, а {self.aw._say(path[-1], rel, obj)}."

    # ─── где ─────────────────────────────────────────────────────
    def where(self, subj: str) -> Optional[str]:
        found = self.lookup(subj, "LOCATED_IN")
        if not found:
            # «рыбы живут в воде» могло лечь как умение «жить в воде»
            for act, path in self.lookup(subj, "CAN_DO"):
                if act.startswith(("жить в ", "жить на ", "обитать в ", "расти в ", "водиться в ")):
                    place = act.split(" ", 2)[2]
                    prep = act.split(" ")[1]
                    self._note("inheritance" if len(path) > 1 else "fact_lookup",
                               [{"s": subj, "rel": "CAN_DO", "o": act, "verdict": True, "path": path}])
                    return f"{self.sem.r.cap(subj)} живёт {prep} {place}." + self._because(subj, path, "CAN_DO", act)
            return None
        places = [o for o, _ in found]
        path = found[0][1]
        self._note("inheritance" if len(path) > 1 else "fact_lookup",
                   [{"s": subj, "rel": "LOCATED_IN", "o": places[0], "verdict": True, "path": path}])
        r = self.sem.r
        where = r.join([f"{'на' if p in ('суша', 'земля', 'дерево') else 'в'} {r.noun(p, 'loct')}" for p in places])
        return f"{r.cap(subj)} живёт {where}." + self._because(subj, path, "LOCATED_IN", places[0])

    # ─── что делает с чем: «что ест лев?» ───────────────────────
    def action_object(self, subj: str, verb: str) -> Optional[str]:
        hits = [(act, path) for act, path in self.lookup_all(subj, "CAN_DO")
                if act.split(" ", 1)[0] == verb and " " in act]
        if not hits:
            return None
        objs = list(dict.fromkeys(a.split(" ", 1)[1] for a, _ in hits))
        path = hits[0][1]
        self._note("inheritance" if len(path) > 1 else "fact_lookup",
                   [{"s": subj, "rel": "CAN_DO", "o": hits[0][0], "verdict": True, "path": path}])
        r = self.sem.r
        return (f"{r.cap(subj)} {r.verb(verb)} {r.join(objs)}."
                + self._because(subj, path, "CAN_DO", hits[0][0]))

    def lookup_all(self, subj: str, rel: str) -> List[Tuple[str, List[str]]]:
        chain = [(subj, [subj])] + self.aw.ancestors(subj)
        out, seen = [], set()
        denied = {normalize(f["target"]) for f in self.aw._out(subj, "NOT_" + rel)}
        for node, path in chain:
            for f in self.aw._out(node, rel):
                o = normalize(f["target"])
                if o not in seen and o not in denied:
                    seen.add(o)
                    out.append((o, path))
        return out

    # ─── чем: «чем можно резать хлеб?» ──────────────────────────
    def instrument(self, verb: str) -> Optional[str]:
        # «нож нужен, чтобы резать хлеб» — цель могла лечь с объектом
        rows = self.core.db.fetchall("SELECT subject, object FROM learning_journal WHERE relation='USED_FOR' "
                                     "AND status='active' AND (object=? OR object LIKE ?)", (verb, verb + " %"))
        found = list(dict.fromkeys((normalize(s), normalize(o)) for s, o in rows))
        if not found:
            return None
        self._note("reverse_lookup", [{"s": t, "rel": "USED_FOR", "o": o, "verdict": True, "path": [t]}
                                      for t, o in found[:3]])
        r = self.sem.r
        tools = list(dict.fromkeys(t for t, _ in found))
        t, o = found[0]
        return f"{r.cap(r.join([r.noun(x, 'ablt') for x in tools]))}: {t} {needed(self.core, t)}, чтобы {o}."

    # ─── чем отличается ─────────────────────────────────────────
    def difference(self, a: str, b: str) -> Optional[str]:
        aw, r = self.aw, self.sem.r
        fa = {(f["relation"], normalize(f["target"])) for rel in COMPARE_RELS for f in aw._out(a, rel)}
        fb = {(f["relation"], normalize(f["target"])) for rel in COMPARE_RELS for f in aw._out(b, rel)}
        if not fa or not fb:
            missing = a if not fa else b
            return f"Про {r.noun(missing, 'accs')} я пока мало знаю, поэтому сравнить не могу. Расскажешь?"
        only_a, only_b = sorted(fa - fb), sorted(fb - fa)
        same = sorted(fa & fb)
        parts = []
        cat_a = [o for rel, o in only_a if rel == "IS_A"]
        cat_b = [o for rel, o in only_b if rel == "IS_A"]
        if cat_a and cat_b:
            parts.append(f"{r.cap(a)} — это {cat_a[0]}, а {b} — {cat_b[0]}.")
        rest_a = [aw._say(a, rel, o) for rel, o in only_a if rel != "IS_A"][:2]
        rest_b = [aw._say(b, rel, o) for rel, o in only_b if rel != "IS_A"][:2]
        if rest_a:
            parts.append(r.cap("; ".join(rest_a)) + (f", а про {r.noun(b, 'accs')} я такого не знаю." if not rest_b else "."))
        if rest_b:
            parts.append(r.cap("; ".join(rest_b)) + ".")
        if same:
            rel, o = same[0]
            parts.append(f"А общее у них: оба — {o}." if rel == "IS_A" else
                         f"А общее у них: {aw._say(a, rel, o)}, и {b} тоже.")
        if not parts:
            return f"Я не знаю, чем {a} отличается от {r.noun(b, 'gent')}: всё, что я про них знаю, у них общее."
        self._note("describe")
        return " ".join(parts)

    # ─── свои вещи и питомцы: «у меня есть собака» + «её зовут Бобик» ───
    def _owner_word(self, owner: str, case: str = "nomn", noun: str = "") -> str:
        sem = self.sem
        if owner in (sem.speaker, sem.SELF):
            base = "твой" if owner == sem.speaker else "мой"
            morph = self.core._get_morph_safe()
            n = next((p for p in morph.parse(noun) if p.tag.POS == "NOUN"), None) if morph and noun else None
            a = next((p for p in morph.parse(base) if p.tag.POS in ("ADJF", "NPRO")), None) if morph else None
            if n is not None and a is not None:
                want = {case, n.tag.gender or "masc", "sing"}
                if case == "accs" and n.tag.gender == "masc" and n.tag.animacy == "anim":
                    want.add("anim")                  # «твоего кота», но «твой дом»
                f = a.inflect(want)
                if f:
                    return f.word
            fem = {"nomn": "твоя", "accs": "твою"} if owner == sem.speaker else {"nomn": "моя", "accs": "мою"}
            return fem.get(case, fem["nomn"])
        name = sem.u.persons.name_of(owner) if sem.u.persons else None
        return name or owner

    def _owners(self, individual: str) -> List[str]:
        return [normalize(r[0]) for r in self.core.db.fetchall(
            "SELECT subject FROM learning_journal WHERE relation='HAS' AND object=? AND status='active'",
            (normalize(individual),))]

    def name_owned(self, kind: str, name: str, text: str) -> Optional[str]:
        """Не «все собаки зовутся Бобик», а «вот эта собака, которая есть у тебя, — Бобик»."""
        sem, u = self.sem, self.sem.u
        owners = [p for p in (sem.speaker,) if kind in [normalize(x) for x in u._out(p, "HAS")]]
        if not owners:
            return None
        owner, ind = owners[0], normalize(name)
        u._learn(ind, "IS_A", kind, text=text)
        u._learn(owner, "HAS", ind, text=text)
        self.core._last_statement = None
        self._note("learning")
        r = sem.r
        u.set_topic(ind)
        return f"Запомнила: {self._owner_word(owner, 'accs', kind)} {r.noun(kind, 'accs')} зовут {name.capitalize()}."

    def name_of_owned(self, kind: str, owner: Optional[str]) -> Optional[str]:
        owner = owner or self.sem.speaker
        has = [normalize(x) for x in self.sem.u._out(owner, "HAS")]
        names = [x for x in has if self.aw._has(x, "IS_A", kind)]
        if not names:
            if owner != self.sem.speaker:
                return None
            r = self.sem.r
            self._note("admit")
            if kind in has:
                self.sem.u.pending = {"kind": "pet_name", "thing": kind, "ts": __import__("time").time()}
                return f"Ты не говорил, как зовут {self._owner_word(owner, 'accs', kind)} {r.noun(kind, 'accs')}. Как?"
            return f"Не знаю: ты не говорил мне, что у тебя есть {kind}. Расскажешь?"
        self._note("fact_lookup", [{"s": names[0], "rel": "IS_A", "o": kind, "verdict": True, "path": [names[0]]}])
        r = self.sem.r
        return f"{r.cap(self._owner_word(owner, 'accs', kind))} {r.noun(kind, 'accs')} зовут {names[0].capitalize()}."

    def describe_individual(self, node: str) -> Optional[str]:
        owners = [o for o in self._owners(node) if self.sem.is_person(o)]
        if not owners:
            return None
        kinds = [normalize(f["target"]) for f in self.aw._out(node, "IS_A")]
        r, u = self.sem.r, self.sem.u
        head = f"{node.capitalize()} — {self._owner_word(owners[0], 'nomn', kinds[0])} {kinds[0]}." if kinds else \
            f"{node.capitalize()} — это то, что есть у {self._owner_word(owners[0])}."
        if owners[0] not in (self.sem.speaker, self.sem.SELF) and kinds:
            head = f"{node.capitalize()} — {kinds[0]} {r.noun(self._owner_word(owners[0]).lower(), 'gent').capitalize()}."
        more = []
        for rel in ("LIKES", "CAN_DO", "HAS_PROPERTY"):
            items = u._out(node, rel)
            if items:
                more.append(self.sem.say(self.sem_prop(node, rel, items)))
        self._note("describe")
        return " ".join([head] + [r.cap(m.replace(node, node.capitalize(), 1)) + "." for m in more])

    def sem_prop(self, node, rel, items):
        from speech.semantics import Prop
        return Prop(node, rel, items[0], extra={"list": items})

    # ─── где человек живёт и где был ────────────────────────────
    def where_person(self, person: str) -> Optional[str]:
        places = [normalize(x) for x in self.sem.u._out(person, "LOCATED_IN")]
        if not places:
            return None
        r = self.sem.r
        who = "Ты живёшь" if person == self.sem.speaker else f"{self.sem.u.persons.name_of(person) or person} живёт"
        self._note("fact_lookup", [{"s": person, "rel": "LOCATED_IN", "o": places[0], "verdict": True,
                                    "path": [person]}])
        return f"{who} в {proper(self.core, r.noun(places[0], 'loct'))}."

    def where_was(self, person: str, when: Optional[str]) -> Optional[str]:
        lv = getattr(self.core, "levels", None)
        if lv is None:
            return None
        day = lv._when(when)[1] if when else None
        events = [e for e in lv.recall_events(day=day, limit=10)
                  if (person == self.sem.speaker and e["actor"] == "ты") or normalize(e["actor"] or "") == person]
        events = [e for e in events if e.get("place")]
        if not events:
            return None
        e = events[0]
        verb = self.sem.r.verb(e["action"], tense="past", gender="masc") if e["action"] else "был"
        return (f"{(when or '').capitalize() + ' ' if when else ''}ты {verb} {e['place']}.").strip().capitalize()


def proper(core, word: str) -> str:
    """Иркутск, Москва — с большой буквы, если это имя собственное."""
    morph = core._get_morph_safe()
    if morph and any({"Geox", "Name", "Surn"} & set(str(p.tag).replace(" ", ",").split(",")) for p in morph.parse(word)[:2]):
        return word.capitalize()
    return word
