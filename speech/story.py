"""Маленькие рассказы из того, что я знаю: «Какого цвета небо?», «Расскажи сказку».

Трёхлетка знает цвета вещей и умеет пересказать простую сказку: жил-был, пошёл, встретил,
подружились. Сказка здесь не заучена — она собирается из знаний о мире: кто где живёт,
кто что умеет, какой он. Знаю больше — сказки разнообразнее.
"""
import random
import re
from typing import List, Optional

COLORS = {"белый", "чёрный", "красный", "оранжевый", "жёлтый", "зелёный", "голубой", "синий", "фиолетовый",
          "розовый", "коричневый", "серый", "рыжий", "золотой", "серебряный", "прозрачный"}


class Story:
    def __init__(self, understanding, morph):
        self.u = understanding
        self.morph = morph
        self.told: List[str] = []

    # ─── слова ───
    def _p(self, w: str):
        return self.morph.parse(w)[0]

    def _gender(self, noun: str) -> str:
        p = self._p(noun)
        return p.tag.gender or "masc"

    def _adj(self, adj: str, noun: str) -> str:
        """«голубой» + «небо» → «голубое»."""
        p = self._p(adj)
        g = self._gender(noun)
        n = self._p(noun)
        grams = {"plur"} if n.tag.number == "plur" else {g}
        f = p.inflect(grams | {"nomn"})
        return f.word if f else adj

    def _past(self, verb: str, subj: str) -> str:
        p = self._p(verb)
        f = p.inflect({"past", self._gender(subj)})
        return f.word if f else verb

    def _form(self, w: str, case: str) -> str:
        try:
            return self.u._form(w, case)
        except Exception:
            return w

    @staticmethod
    def _cap(s: str) -> str:
        return s[:1].upper() + s[1:] if s else s

    # ─── цвет ───
    def color(self, text: str) -> Optional[str]:
        m = re.fullmatch(r"\s*(?:а\s+)?какого\s+цвета\s+(?:бывает\s+|у\s+)?(.+?)\s*\??\s*", text.lower())
        if not m:
            return None
        words = m.group(1).split()
        noun = self._p(words[-1]).normal_form
        known = self.u.means(noun) or noun
        props = [p for p in self.u._out(known, "HAS_PROPERTY") if p in COLORS]
        if not props:
            for parent in self.u._out(known, "IS_A")[:3]:      # цвет рода: «трава зелёная» → осока зелёная
                props = [p for p in self.u._out(parent, "HAS_PROPERTY") if p in COLORS]
                if props:
                    break
        if not props:
            return f"Не знаю, какого цвета {words[-1]}. Скажешь?"
        cols = [self._adj(c, known) for c in props[:2]]
        return self._cap(f"{known} {' или '.join(cols)}.")

    # ─── сказка ───
    def tale(self, text: str) -> Optional[str]:
        t = text.lower().strip(" .!?")
        if not re.fullmatch(r"(?:а\s+)?(?:расскажи|придумай|сочини)(?:\s+мне)?(?:\s+ещё)?(?:\s+(?:какую-нибудь|"
                            r"новую|одну|ещё))?\s+(?:сказку|сказочку|историю)(?:\s+.*)?", t):
            return None
        animals = [a for a in self.u._in("животное", "IS_A") + self.u._in("птица", "IS_A")
                   if " " not in a and self._p(a).tag.POS == "NOUN"]
        fresh = [a for a in animals if a not in self.told] or animals
        if len(animals) < 2:
            return "Я пока знаю мало зверей, чтобы сочинить сказку. Расскажи мне про кого-нибудь!"
        # герой — тот, о ком я знаю больше всего
        def known(a):
            return len(self.u._out(a, "CAN_DO")) + len(self.u._out(a, "LOCATED_IN")) + len(self.u._out(a, "HAS_PROPERTY"))
        random.shuffle(fresh)
        hero = max(fresh[:6], key=known)
        friend = random.choice([a for a in animals if a != hero])
        self.told.append(hero)
        lines = [f"{self._cap(self._past('жить', hero))}-{self._past('быть', hero)} {hero}."]
        he = {"masc": "Он", "femn": "Она", "neut": "Оно"}[self._gender(hero)]
        home = self.u._out(hero, "LOCATED_IN")
        if home:
            lines.append(f"{he} {self._past('жить', hero)} {self._where(home[0])}.")
        props = self.u._out(hero, "HAS_PROPERTY")
        if props:
            lines.append(f"{he} {self._past('быть', hero)} {self._adj_short(props[0], hero)}.")
        lines.append(f"Однажды {hero} {self._past('пойти', hero)} гулять и {self._past('встретить', hero)} "
                     f"{self._form(friend, 'accs')}.")
        can = [c for c in self.u._out(friend, "CAN_DO") if " " not in c][:1]
        if can:
            lines.append(f"{self._cap(friend)} {self._past('уметь', friend)} {can[0]} и {self._past('показать', friend)}, "
                         f"как это делается.")
        lines.append("Они подружились и стали играть вместе. Вот и сказке конец!")
        return " ".join(lines)

    def _where(self, place: str) -> str:
        from speech.understanding import ON_PLACES
        prep = "на" if place in ON_PLACES else "в"
        return f"{prep} {self._form(place, 'loct')}"

    def _adj_short(self, adj: str, noun: str) -> str:
        return self._adj(adj, noun)

    def answer(self, text: str) -> Optional[str]:
        return self.color(text) or self.tale(text)
