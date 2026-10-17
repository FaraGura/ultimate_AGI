# echo_core/core_schemas.py
"""
Ядро (уровень 0) — врождённые принципы мира. Аналог «core knowledge» младенца
(Spelke: объекты, существа, число, пространство) и образных схем (Mandler: вместилище,
опора, путь, живое/неживое, контакт).

Это НЕ факты про конкретные вещи («кошка — животное»), а ПРАВИЛА С ПЕРЕМЕННЫМИ,
которые работают для любого предмета, даже незнакомого:

  • шкалы свойств: температура, влажность, целостность, чистота, наполненность…
  • действие сдвигает предмет по шкале: «согреть» → теплее, «намочить» → мокрее;
  • обратный вывод (абдукция): «мокрый» → значит, касался жидкости;
    «разбитый» → значит, упал или его ударили;
  • контакт: предметы влияют друг на друга, только соприкасаясь;
  • опора: без опоры предмет падает; хрупкое от падения бьётся;
  • вместилище: если A в B, а B в C, то A в C;
  • живое двигается само, неживое — только если его толкнуть.

Правила живут в коде и не переписываются разговором: это фундамент, на котором
строятся все остальные уровни памяти. Конкретику (что хрупкое, что жидкость,
что даёт тепло) ядро берёт из семантической памяти — поэтому выводы растут
вместе со знаниями.
"""
import re
from typing import Dict, List, Optional, Tuple

# ─── Шкалы свойств: от меньшего к большему ───────────────────────
SCALES: Dict[str, List[str]] = {
    "температура": ["ледяной", "холодный", "прохладный", "тёплый", "горячий", "раскалённый"],
    "влажность": ["сухой", "влажный", "мокрый"],
    "целостность": ["разбитый", "треснувший", "целый"],
    "чистота": ["грязный", "чистый"],
    "наполненность": ["пустой", "полный"],
    "освещённость": ["тёмный", "светлый"],
    "твёрдость": ["жидкий", "мягкий", "твёрдый"],
}
SCALE_WORD = {"температура": ("теплее", "холоднее"), "влажность": ("мокрее", "суше"),
              "чистота": ("чище", "грязнее"), "освещённость": ("светлее", "темнее"),
              "наполненность": ("полнее", "пустее"), "целостность": ("целее", "повреждённее"),
              "твёрдость": ("твёрже", "мягче")}

# ─── Действия: какую шкалу и куда сдвигают ───────────────────────
ACTIONS: Dict[str, Tuple[str, int, str]] = {
    # глагол (лемма): (шкала, направление, как это называется)
    "нагреть": ("температура", +1, "нагревание"), "согреть": ("температура", +1, "нагревание"),
    "подогреть": ("температура", +1, "нагревание"), "греть": ("температура", +1, "нагревание"),
    "разогреть": ("температура", +1, "нагревание"), "вскипятить": ("температура", +2, "кипячение"),
    "охладить": ("температура", -1, "охлаждение"), "остудить": ("температура", -1, "охлаждение"),
    "заморозить": ("температура", -2, "заморозка"), "остыть": ("температура", -1, "остывание"),
    "намочить": ("влажность", +2, "контакт с жидкостью"), "облить": ("влажность", +2, "контакт с жидкостью"),
    "полить": ("влажность", +1, "контакт с жидкостью"), "окунуть": ("влажность", +2, "контакт с жидкостью"),
    "помыть": ("чистота", +1, "мытьё"), "вымыть": ("чистота", +1, "мытьё"), "постирать": ("чистота", +1, "стирка"),
    "высушить": ("влажность", -2, "сушка"), "сушить": ("влажность", -1, "сушка"), "вытереть": ("влажность", -1, "вытирание"),
    "испачкать": ("чистота", -1, "контакт с грязью"), "запачкать": ("чистота", -1, "контакт с грязью"),
    "разбить": ("целостность", -2, "удар"), "сломать": ("целостность", -2, "удар"),
    "наполнить": ("наполненность", +1, "наполнение"), "налить": ("наполненность", +1, "наполнение"),
    "вылить": ("наполненность", -1, "опустошение"), "выпить": ("наполненность", -1, "опустошение"),
    "опустошить": ("наполненность", -1, "опустошение"), "съесть": ("наполненность", -1, "опустошение"),
    "осветить": ("освещённость", +1, "свет"), "растопить": ("твёрдость", -1, "нагревание"),
}
# Куда действие приводит предмет (если он был «ниже»): согреть → тёплый, вскипятить → горячий
TARGETS = {"согреть": "тёплый", "подогреть": "тёплый", "нагреть": "горячий", "разогреть": "горячий",
           "греть": "тёплый", "вскипятить": "горячий", "охладить": "холодный", "остудить": "прохладный",
           "остыть": "прохладный", "заморозить": "ледяной", "намочить": "мокрый", "облить": "мокрый",
           "полить": "влажный", "окунуть": "мокрый", "высушить": "сухой", "сушить": "сухой", "вытереть": "сухой",
           "помыть": "чистый", "вымыть": "чистый", "постирать": "чистый", "испачкать": "грязный",
           "запачкать": "грязный", "разбить": "разбитый", "сломать": "разбитый", "наполнить": "полный",
           "налить": "полный", "вылить": "пустой", "выпить": "пустой", "опустошить": "пустой", "съесть": "пустой"}
# Мытьё сначала мочит: «помыть» → чище И мокрее
SIDE_EFFECTS = {"помыть": [("влажность", +2)], "вымыть": [("влажность", +2)], "постирать": [("влажность", +2)]}

# ─── Места и среды: попасть туда = испытать действие ─────────────
PLACES: Dict[str, Tuple[str, int]] = {
    "солнце": ("температура", +1), "огонь": ("температура", +2), "плита": ("температура", +2),
    "костёр": ("температура", +2), "печь": ("температура", +2), "батарея": ("температура", +1),
    "холодильник": ("температура", -1), "морозилка": ("температура", -2), "снег": ("температура", -1),
    "лёд": ("температура", -1), "мороз": ("температура", -1),
    "вода": ("влажность", +2), "дождь": ("влажность", +2), "лужа": ("влажность", +2), "река": ("влажность", +2),
    "море": ("влажность", +2), "грязь": ("чистота", -1), "земля": ("чистота", -1),
}
PLACE_VERBS = {"положить", "поставить", "бросить", "кинуть", "поднести", "вынести", "отнести", "оставить",
               "опустить", "уронить", "засунуть", "держать", "сунуть"}

# ─── Обратный вывод: состояние → что с предметом происходило ─────
ABDUCTION: Dict[str, Tuple[str, str]] = {
    # прилагательное (лемма): (что с предметом было — глагол прошедшего времени м.р., кандидаты-причины)
    "мокрый": ("касался жидкости", "жидкость"),
    "влажный": ("касался жидкости или влажного воздуха", "жидкость"),
    "горячий": ("был рядом с источником тепла или его нагрели", "тепло"),
    "тёплый": ("получил тепло — от солнца, тела или нагревания", "тепло"),
    "холодный": ("отдал тепло: был на холоде или его охладили", "холод"),
    "разбитый": ("упал или его ударили", None),
    "сломанный": ("испытал удар, падение или нагрузку", None),
    "грязный": ("касался грязи, земли или пыли", None),
    "пустой": ("опустел: содержимое вылили, выпили, съели или забрали", None),
    "растаявший": ("получил тепло", "тепло"),
    "мёрзлый": ("долго был на холоде", "холод"),
    "сухой": ("высох: вода испарилась или его вытерли", None),
}
STATE_VERBS_PAST = {  # «трава намокла» / «лёд растаял» — тоже состояние
    "намокнуть": "мокрый", "промокнуть": "мокрый", "растаять": "растаявший", "замёрзнуть": "мёрзлый",
    "замерзнуть": "мёрзлый", "разбиться": "разбитый", "сломаться": "сломанный", "испачкаться": "грязный",
    "нагреться": "горячий", "остыть": "холодный", "высохнуть": "сухой",
}

# ─── Объектные принципы (Spelke) и образные схемы (Mandler) ──────
PRINCIPLES = [
    ("контакт", "Предметы влияют друг на друга, только соприкасаясь: чтобы что-то изменилось, "
                "его должно что-то коснуться — рука, вода, огонь или воздух."),
    ("целостность", "Предмет — одно целое: если тянуть за часть, движется весь предмет."),
    ("непрерывность", "Предмет движется по непрерывному пути и не исчезает, даже когда его не видно."),
    ("опора", "Без опоры предмет падает вниз; хрупкий предмет от падения может разбиться."),
    ("вместилище", "Если A внутри B, а B внутри C, то A тоже внутри C."),
    ("живое и неживое", "Живое существо может двигаться само и хочет чего-то; неживой предмет "
                        "движется, только если его толкнуть, бросить или понесёт ветер или вода."),
    ("потребности живого", "Живому нужны еда, вода и воздух; без них ему плохо."),
]

FRAGILE_DEFAULT = ["чашка", "стакан", "тарелка", "яйцо", "стекло", "окно", "зеркало", "ваза", "лампочка", "бутылка"]
LIQUIDS_DEFAULT = ["вода", "молоко", "сок", "чай", "дождь", "роса", "кофе", "суп"]


class CoreSchemas:
    def __init__(self, core):
        self.core = core
        self.aw = core.awareness
        self.morph = core._get_morph_safe()

    # ─── морфология ───
    def _lemma(self, w: str) -> str:
        return self.morph.parse(w)[0].normal_form if self.morph else w

    def _lemmas(self, w: str) -> List[str]:
        if not self.morph:
            return [w]
        out = []
        for p in self.morph.parse(w)[:4]:
            if p.normal_form not in out:
                out.append(p.normal_form)
        return out

    def _adj(self, lemma: str, noun: str, degree: str = "") -> str:
        """согласовать прилагательное с предметом: «тёплый» + «вода» → «тёплой»/«тёплая»."""
        if not self.morph:
            return lemma
        n = self.morph.parse(noun)[0].tag
        a = self.morph.parse(lemma)[0]
        want = {"nomn", "plur"} if n.number == "plur" else {"nomn", n.gender or "masc"}
        f = a.inflect(want)
        return f.word if f else lemma

    def _form(self, word: str, *g) -> str:
        return self.aw._form(word, *g)

    def _is_a(self, x: str, cat: str) -> bool:
        try:
            return bool(self.aw.judge(x, "IS_A", cat)[0])
        except Exception:
            return False

    def _has_prop(self, x: str, prop: str) -> bool:
        try:
            return bool(self.aw.judge(x, "HAS_PROPERTY", prop)[0])
        except Exception:
            return False

    def is_fragile(self, x: str) -> bool:
        return x in FRAGILE_DEFAULT or self._has_prop(x, "хрупкий")

    def is_liquid(self, x: str) -> bool:
        return x in LIQUIDS_DEFAULT or self._is_a(x, "жидкость")

    def is_alive(self, x: str) -> bool:
        return self._is_a(x, "живое существо") or self._is_a(x, "животное") or self._is_a(x, "растение")

    # ─── шкалы ───
    def scale_of(self, adj_lemma: str) -> Optional[Tuple[str, int]]:
        for name, values in SCALES.items():
            if adj_lemma in values:
                return name, values.index(adj_lemma)
        return None

    def shift(self, scale: str, start: Optional[int], delta: int, target: Optional[str] = None
              ) -> Tuple[Optional[str], str]:
        values = SCALES[scale]
        up, down = SCALE_WORD.get(scale, ("больше", "меньше"))
        comparative = up if delta > 0 else down
        if target in values:
            t = values.index(target)
            if start is None or (delta > 0 and t > start) or (delta < 0 and t < start):
                return target, comparative
        if start is None:
            return None, comparative
        idx = max(0, min(len(values) - 1, start + delta))
        return values[idx], comparative

    # ═════════════ ПРЕДСКАЗАНИЕ: «что будет, если …» ═════════════
    def predict(self, text: str) -> Optional[str]:
        """«Что будет, если холодный чай согреть?» → «Чай станет теплее — тёплым…»"""
        words = re.findall(r"[а-яё]+", text.lower())
        if not words or not self.morph:
            return None
        action, place, obj, obj_state = None, None, None, None
        for i, w in enumerate(words):
            for lemma in self._lemmas(w):
                if lemma in ACTIONS and not action:
                    action = lemma
                if lemma in PLACE_VERBS and not action:
                    action = lemma
        # место: «на солнце», «в холодильник», «под дождь» — только после предлога
        in_pp = set()
        for m in re.finditer(r"\b(на|в|во|под|к|ко|у)\s+([а-яё]+)", text.lower()):
            in_pp.add(m.group(2))
            for lemma in self._lemmas(m.group(2)):
                if lemma in PLACES and not place:
                    place = lemma
        # предмет и его исходное состояние
        self._obj_word = None
        for w in words:
            ps = self.morph.parse(w)
            p = ps[0]
            if any(x.tag.POS in ("ADJF", "ADJS") for x in ps[:2]):
                for x in ps[:3]:
                    if self.scale_of(x.normal_form):
                        obj_state = x.normal_form
                        break
                if obj_state:
                    continue
            if w in in_pp or w in ("что", "если", "будет"):
                continue
            noun = next((x for x in ps[:3] if x.tag.POS == "NOUN"), None)
            if noun and not obj:
                obj = noun.normal_form
        if not action and not place:
            return None
        if action in ACTIONS:
            scale, delta, process = ACTIONS[action]
            return self._say_change(obj, obj_state, scale, delta, process, action, target=TARGETS.get(action))
        if place:
            scale, delta = PLACES[place]
            process = {"температура": "тепло" if delta > 0 else "холод", "влажность": "жидкость",
                       "чистота": "грязь"}.get(scale, place)
            parts = []
            if action in ("уронить", "бросить", "кинуть") and obj and self.is_fragile(obj):
                parts.append(self._fall(obj))
            parts.append(self._say_change(obj, obj_state, scale, delta, None, None, place=place))
            return " ".join(p for p in parts if p)
        if action in ("уронить", "бросить", "кинуть") and obj:
            return self._fall(obj)
        return None

    def _fall(self, obj: str) -> str:
        if self.is_fragile(obj):
            return (f"{self._cap(obj)} упадёт — без опоры всё падает вниз. А {obj} — хрупкий предмет, "
                    "поэтому от удара о пол может разбиться.")
        if self.is_alive(obj):
            return f"{self._cap(obj)} упадёт, если не удержится — без опоры всё падает. Но живое может само подняться."
        return f"{self._cap(obj)} упадёт — без опоры всё падает вниз."

    def _say_change(self, obj, obj_state, scale, delta, process, action, place=None, target=None) -> str:
        start = None
        if obj_state:
            s = self.scale_of(obj_state)
            if s and s[0] == scale:
                start = s[1]
        if target is None and place and obj_state:
            target = None
        new, comp = self.shift(scale, start, delta, target if (start is not None or obj) else None)
        who = obj or "оно"
        subj = self._cap(who)
        verb = "станет" if not (obj and self.morph and self.morph.parse(obj)[0].tag.number == "plur") else "станут"
        if new and obj and start is not None:
            result = f"{subj} {verb} {comp} — {self._form_instr(new, obj)}"
        elif new and obj:
            result = f"{subj} {verb} {self._form_instr(new, obj)}"
        else:
            result = f"{subj} {verb} {comp}"
        why = []
        if place:
            sem = self._semantic_reason(place, scale, delta)
            why.append(sem or f"{place} {'даёт тепло' if (scale == 'температура' and delta > 0) else 'меняет его состояние'}")
            why.append("а предметы меняются, когда их что-то касается")
        elif process:
            why.append({"нагревание": "при нагревании предмет получает тепло",
                        "кипячение": "при кипячении вода получает много тепла",
                        "охлаждение": "при охлаждении предмет отдаёт тепло",
                        "заморозка": "на морозе предмет отдаёт тепло",
                        "остывание": "остывая, предмет отдаёт тепло воздуху",
                        "контакт с жидкостью": "жидкость остаётся на том, чего коснулась",
                        "сушка": "при сушке вода испаряется",
                        "мытьё": "вода смывает грязь",
                        "удар": "от удара предмет ломается",
                        "наполнение": "внутрь что-то налили или положили",
                        "опустошение": "содержимое забрали"}.get(process, process))
        extra = []
        if action in SIDE_EFFECTS:
            for sc, d in SIDE_EFFECTS[action]:
                n2, c2 = self.shift(sc, None, d)
                extra.append(f"и сначала станет {c2}")
        if scale == "температура" and obj and (obj == "лёд" or obj == "снег") and delta > 0:
            extra.append("а лёд от тепла тает и становится водой" if obj == "лёд" else "а снег от тепла тает")
        if scale == "температура" and obj and self.is_liquid(obj) and delta >= 2:
            extra.append("и закипит" if action == "вскипятить" else "а если греть долго — закипит")
        if scale == "температура" and obj == "вода" and delta < 0:
            extra.append("а на сильном холоде вода замерзает и становится льдом")
        return result + (", " + ", ".join(extra) if extra else "") + (": " + ", ".join(why) if why else "") + "."

    def _form_instr(self, adj: str, noun: str) -> str:
        """«станет теплее — тёплым» (творительный падеж)."""
        if not self.morph:
            return adj
        n = self.morph.parse(noun)[0].tag
        a = self.morph.parse(adj)[0]
        want = {"ablt", "plur"} if n.number == "plur" else {"ablt", n.gender or "masc"}
        f = a.inflect(want)
        return f.word if f else adj

    def _semantic_reason(self, place: str, scale: str, delta: int) -> Optional[str]:
        """Взять объяснение из семантической памяти: «солнце даёт тепло»."""
        try:
            effects = [r[0] for r in self.core.db.fetchall(
                "SELECT object FROM learning_journal WHERE subject=? AND relation='CAUSES' AND status='active'",
                (place,))]
        except Exception:
            effects = []
        if scale == "температура" and delta > 0 and "тепло" in effects:
            return f"{place} даёт тепло"
        if scale == "температура" and delta < 0 and "холод" in effects:
            return f"{place} даёт холод"
        if scale == "влажность" and self.is_liquid(place):
            return f"{place} — это жидкость"
        return None

    # ═════════════ ОБРАТНЫЙ ВЫВОД: «почему он мокрый?» ═════════════
    def explain_state(self, text: str) -> Optional[str]:
        """«Почему трава мокрая?» / «Если чашка мокрая, что это значит?» → что с ней было."""
        words = re.findall(r"[а-яё]+", text.lower())
        if not words or not self.morph:
            return None
        state, obj = None, None
        for w in words:
            for p in self.morph.parse(w)[:3]:
                if p.normal_form in ABDUCTION and p.tag.POS in ("ADJF", "ADJS", "PRTF", "PRTS"):
                    state = p.normal_form
                    break
                if p.tag.POS == "VERB" and p.normal_form in STATE_VERBS_PAST:
                    state = STATE_VERBS_PAST[p.normal_form]
                    break
            if state:
                break
        if not state:
            return None
        surface = None
        for w in words:
            p = self.morph.parse(w)[0]
            if p.tag.POS == "NOUN" and p.normal_form not in ("что", "это"):
                obj = p.normal_form
                surface = w if p.tag.number == "plur" and p.tag.case == "nomn" else obj
                break
        meaning, kind = ABDUCTION[state]
        who = self._cap(surface or obj) if obj else "Оно"
        candidates = self._candidates(kind, obj)
        tail = ""
        if candidates:
            tail = " Например: " + ", ".join(candidates[:3]) + "."
        rule = {"жидкость": "Мокрым предмет становится, только если его коснулась жидкость.",
                "тепло": "Тёплым предмет становится, только получив тепло.",
                "холод": "Холодным предмет становится, когда отдаёт тепло."}.get(kind, "")
        verb = self._past("оно" if not obj else (surface if surface and surface != obj else obj), meaning)
        return f"{who} {verb}.{(' ' + rule) if rule else ''}{tail}".replace("  ", " ")

    def _past(self, noun: str, meaning: str) -> str:
        """Согласовать «касался» с родом предмета: трава касалась, лёд касался."""
        if not self.morph:
            return meaning
        g = self.morph.parse("окно")[0].tag if noun == "оно" else self.morph.parse(noun)[0].tag
        if g.number == "plur":
            plur = {"касался": "касались", "был": "были", "получил": "получили", "отдал": "отдали", "упал": "упали",
                    "испытал": "испытали", "опустел": "опустели", "высох": "высохли"}
            out = re.sub(r"\b(" + "|".join(plur) + r")\b", lambda m: plur[m.group(1)], meaning)
            return out.replace("его ", "их ")
        verbs = ("касался", "был", "получил", "отдал", "упал", "испытал", "опустел", "высох")
        ends = {"femn": {"касался": "касалась", "высох": "высохла"}, "neut": {"касался": "касалось", "высох": "высохло"}}
        if g.gender in ("femn", "neut"):
            suffix = "а" if g.gender == "femn" else "о"
            pron = "её" if g.gender == "femn" else "его"
            out = re.sub(r"\b(" + "|".join(verbs) + r")\b",
                         lambda m: ends[g.gender].get(m.group(1), m.group(1) + suffix), meaning)
            return out.replace("его ", pron + " ")
        return meaning

    def _candidates(self, kind: Optional[str], obj: Optional[str]) -> List[str]:
        if not kind:
            return []
        db = self.core.db
        out = []
        if kind == "жидкость":
            rows = db.fetchall("SELECT subject FROM learning_journal WHERE relation='IS_A' AND object='жидкость' "
                               "AND status='active'")
            out += [r[0] for r in rows]
            if obj and obj in ("трава", "земля", "улица", "дорога", "одежда", "крыша", "листья", "лист"):
                out = ["дождь", "роса"] + out
            else:
                out += ["вода", "дождь"]
        elif kind in ("тепло", "холод"):
            rows = db.fetchall("SELECT subject FROM learning_journal WHERE relation='CAUSES' AND object=? "
                               "AND status='active'", (kind,))
            out += [r[0] for r in rows]
        seen, res = set(), []
        for c in out:
            if c not in seen and c != obj:
                seen.add(c)
                res.append(c)
        return res

    # ═════════════ ВМЕСТИЛИЩЕ: транзитивность «внутри» ═════════════
    def where_is(self, obj: str) -> List[List[str]]:
        """Цепочки «A в B в C» по фактам LOCATED_IN."""
        db = self.core.db
        chains, frontier, seen = [], [[obj]], {obj}
        for _ in range(3):
            nxt = []
            for path in frontier:
                for (place,) in db.fetchall("SELECT object FROM learning_journal WHERE subject=? AND "
                                            "relation='LOCATED_IN' AND status='active'", (path[-1],)):
                    if place in seen:
                        continue
                    seen.add(place)
                    np_ = path + [place]
                    chains.append(np_)
                    nxt.append(np_)
            frontier = nxt
        return chains

    def principles_text(self) -> str:
        return " ".join(f"{i + 1}) {name.capitalize()}: {text}" for i, (name, text) in enumerate(PRINCIPLES))

    @staticmethod
    def _cap(s: str) -> str:
        return s[:1].upper() + s[1:] if s else s
