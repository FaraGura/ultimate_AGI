"""Значения слов — не строка-определение, а смысл, которым можно пользоваться.

Раньше «Щенок — это маленькая собака» ложилось одной строкой «маленькая собака», и
на «Щенок собака?» Эхо отвечала «не знаю». Ребёнок понимает определение иначе:
щенок — это собака (значит, и животное, и умеет всё, что умеет собака), и он маленький.

  определение          «Щенок — это маленькая собака» → щенок IS_A собака, щенок HAS_PROPERTY маленький
                       «Пингвин — это птица, которая не летает» → IS_A птица, NOT_CAN_DO летать
  значение слова       «Огромный значит очень большой» → огромный MEANS большой (сильнее)
                       «Шагать значит идти» → шагать MEANS идти
  противоположность    «Холодный — противоположность горячего» → холодный OPPOSITE горячий (в обе стороны)

Пользоваться значением:
  «Слон огромный» + «Слон большой?»  → да (огромный значит очень большой)
  «Лёд холодный» + «Лёд горячий?»    → нет (холодный — противоположность горячего)
  «Мальчик шагает» + «Мальчик идёт?» → да (шагать значит идти)
  «Что значит огромный?», «Объясни слово щенок», «Придумай предложение со словом щенок»,
  «Какое слово противоположно слову холодный?», «Как сказать „огромный“ по-другому?»
"""
import re
from typing import List, Optional, Tuple

from echo_core.causal_graph import normalize
from speech.frames import ADJ_ALIAS

DEGREE = {"очень", "сильно", "совсем", "слишком", "немного", "чуть", "чуть-чуть", "крайне", "ужасно",
          "весьма", "довольно", "быстро", "медленно", "громко", "тихо"}
PREFER = {"ADJF": ("ADJF", "ADJS", "PRTF"), "NOUN": ("NOUN",), "INFN": ("INFN", "VERB")}
WHICH = r"(?:который|которая|которое|которые|что|кто)"
MEANS_RE = re.compile(r"^\s*(?:слово\s+)?«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?(?:значит|означает|обозначает|"
                      r"это\s+то\s+же(?:\s+самое)?,?\s+что(?:\s+и)?)\s+(.+?)\s*[.!]?$", re.IGNORECASE)
OPP_RE = re.compile(r"^\s*(?:слово\s+)?«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?(?:противоположность|антоним|"
                    r"противоположно|наоборот)\s+(?:слов[ау]\s+)?«?([а-яё-]+)»?\s*[.!]?$", re.IGNORECASE)
OPP2_RE = re.compile(r"^\s*«?([а-яё-]+)»?\s+и\s+«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?"
                     r"(?:противоположности|антонимы|противоположные слова)\s*[.!]?$", re.IGNORECASE)
SYN2_RE = re.compile(r"^\s*«?([а-яё-]+)»?\s+и\s+«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?"
                     r"(?:синонимы|одно и то же|значат одно и то же)\s*[.!]?$", re.IGNORECASE)
ASK_MEAN_RE = re.compile(r"^\s*(?:а\s+)?(?:что\s+(?:значит|означает|обозначает)|объясни|поясни)\s+(?:слово\s+)?"
                         r"«?([а-яё-]+)»?\s*\??$", re.IGNORECASE)
WHAT_IS_RE = re.compile(r"^\s*(?:а\s+)?(?:что\s+такое|кто\s+так(?:ой|ая|ое|ие))\s+«?([а-яё-]+)»?\s*\??$",
                        re.IGNORECASE)
ASK_EXAMPLE_RE = re.compile(r"^\s*(?:придумай|составь|скажи|приведи)\s+(?:мне\s+)?(?:предложение|пример)\s+"
                            r"(?:со\s+словом|с\s+словом|со\s+слово|для\s+слова|на\s+слово)\s+«?([а-яё-]+)»?\s*[.!?]?$",
                            re.IGNORECASE)
ASK_OPP_RE = re.compile(r"^\s*(?:а\s+)?(?:какое\s+слово\s+)?(?:противоположно|противоположность|антоним|"
                        r"что\s+противоположно|скажи\s+наоборот|наоборот)\s+(?:к\s+)?(?:слов[уа]\s+)?«?([а-яё-]+)»?"
                        r"\s*\??$", re.IGNORECASE)
ASK_SYN_RE = re.compile(r"^\s*(?:а\s+)?(?:как\s+(?:сказать|назвать)\s+(?:слово\s+)?«?([а-яё-]+)»?\s+"
                        r"(?:по-другому|иначе|другими словами)|синоним\s+(?:к\s+)?(?:слов[уа]\s+)?«?([а-яё-]+)»?)"
                        r"\s*\??$", re.IGNORECASE)


class Meanings:
    def __init__(self, core):
        self.core = core
        self._queue: list = []
        self._notes: List[str] = []
        self.method = "statement"        # от кого урок: человек — «statement», ИИ-учитель — «ai_teacher»

    @property
    def morph(self):
        return self.core._get_morph_safe()

    @property
    def aw(self):
        return self.core.awareness

    @property
    def u(self):
        return self.core.understanding

    def _p(self, w: str):
        ps = self.morph.parse(w) if self.morph else []
        return ps[0] if ps else None

    def lemma(self, w: str, prefer: Optional[str] = None) -> str:
        p = self._p(w)
        if prefer and self.morph:
            p = next((x for x in self.morph.parse(w)[:5] if x.tag.POS in PREFER.get(prefer, (prefer,))), p)
        if p is None:
            return normalize(w)
        if p.tag.POS in ("ADJF", "ADJS", "PRTF", "PRTS"):
            m = self.morph.parse(p.normal_form)[0] if self.morph else None
            # «хрупкое» → «хрупкий»
            out = normalize(m.inflect({"masc", "sing", "nomn"}).word if m and m.inflect({"masc", "sing", "nomn"})
                            else p.normal_form)
            return ADJ_ALIAS.get(out, out)
        return normalize(p.normal_form)

    def pos(self, w: str) -> str:
        p = self._p(w)
        return str(p.tag.POS or "") if p else ""

    def _learn(self, s: str, rel: str, o: str, text: str, method: Optional[str] = None):
        self.core._current_user_text = text
        method = method or self.method
        conf = 0.6 if method == "ai_teacher" else None      # от ИИ-учителя — с пониженным доверием
        return self.core._learn_fact(s, rel, o, method=method, confidence=conf)

    # ═════════════ Разобрать определение на смысл ═════════════
    def decompose(self, subj: str, gloss: str, text: str = "") -> List[Tuple[str, str, str]]:
        """«маленькая собака» → [(щенок, IS_A, собака), (щенок, HAS_PROPERTY, маленький)];
        «птица, которая не летает» → + (пингвин, NOT_CAN_DO, летать)."""
        if not self.morph or not gloss:
            return []
        gloss = gloss.strip().strip(".!")
        rest = ""
        m = re.match(rf"^(.*?),?\s+{WHICH}\s+(.+)$", gloss)
        if m:
            gloss, rest = m.group(1), m.group(2)
        words = re.findall(r"[а-яё-]+", gloss.lower())
        words = [w for w in words if w not in ("это", "то", "тот", "та", "такой", "такая", "вид", "разновидность")]
        out: List[Tuple[str, str, str]] = []
        # главное слово — существительное, перед ним — признаки («маленькая собака»: «маленькая» бывает
        # и существительным, поэтому сначала ищу слово, которое прилагательным быть не может)
        def noun_only(w):
            ps = self.morph.parse(w)[:3]
            return any(p.tag.POS == "NOUN" and p.tag.case in ("nomn", None) for p in ps) and \
                not any(p.tag.POS in ("ADJF", "PRTF") for p in ps)
        cands = [i for i, w in enumerate(words) if noun_only(w)] or \
            [i for i, w in enumerate(words) if any(p.tag.POS == "NOUN" for p in self.morph.parse(w)[:3])]
        head_i = cands[0] if cands else None
        if head_i is not None:
            head = self.lemma(words[head_i], "NOUN")
            if head and not self.core._same_lemma(head, subj):
                out.append((subj, "IS_A", head))
            for w in words[:head_i]:
                if any(p.tag.POS in ("ADJF", "PRTF") for p in self.morph.parse(w)[:3]) and w not in DEGREE:
                    out.append((subj, "HAS_PROPERTY", self.lemma(w, "ADJF")))
        if rest:
            out += self._clause_facts(subj, rest)
        return out

    def _clause_facts(self, subj: str, clause: str) -> List[Tuple[str, str, str]]:
        """«не летает», «живёт в воде», «умеет плавать» — про само понятие."""
        sem = self.u.sem
        f = sem.parser.parse(f"{subj} {clause}")
        out = []
        for p in sem.props(f):
            if p.s == normalize(subj) or self.core._same_lemma(p.s, subj):
                rel = ("NOT_" + p.rel) if p.neg and not p.rel.startswith("NOT_") else p.rel
                if rel.replace("NOT_", "") in ("IS_A", "HAS_PROPERTY", "CAN_DO", "LOCATED_IN", "HAS", "USED_FOR",
                                               "MADE_OF"):
                    out.append((normalize(subj), rel, p.o))
        return out

    def core_meaning(self, gloss: str) -> str:
        """«очень большой» → «большой», «сильно любить» → «любить»."""
        words = [w for w in re.findall(r"[а-яё-]+", gloss.lower()) if w not in DEGREE]
        return " ".join(self.lemma(w) if len(words) == 1 else w for w in words)

    def on_definition(self, subj: str, rel: str, gloss: str, method: str = "statement"):
        """Хук после того, как ядро запомнило определение: разложить его на смысл —
        после ответа (flush), чтобы ядро не приняло мои же выводы за противоречие."""
        if rel not in ("IS_A", "HAS_DEFINITION") or not gloss:
            return
        if rel == "IS_A" and " " not in gloss.strip():
            return
        self._queue.append((subj, rel, gloss, self.core._current_user_text,
                            "ai_teacher" if method == "ai_teacher" else "statement"))

    def flush(self) -> List[str]:
        """Разложить отложенные определения; вернуть замечания, которые стоит сказать вслух."""
        q, self._queue = list(self._queue), []
        for subj, rel, gloss, text, method in q:
            self._decompose_now(subj, rel, gloss, text, method)
        notes, self._notes = self._notes, []
        return notes

    # ─── качества: «холодное» — это то, что холодное ─────────────
    def quality(self, node: str) -> Optional[str]:
        """«холодное», «горячий» → прилагательное-качество, если у него есть противоположность
        (так «животное» не станет «животным» качеством)."""
        n = normalize(node)
        if not self.morph or " " in n:
            return None
        cands = [n] + [ADJ_ALIAS.get(p.normal_form, p.normal_form) for p in self.morph.parse(n)[:4]
                       if p.tag.POS in ("ADJF", "COMP", "ADJS")]
        for c in dict.fromkeys(cands):
            if self.aw._out(c, "OPPOSITE"):
                return c
        return None

    def quality_facts(self, q: str, rel: str) -> List[str]:
        """Что известно про само качество: «горячее может обжигать» (записано как «горячий» или «горячее»)."""
        out = []
        for form in dict.fromkeys([q, self._neut(q)]):
            out += [normalize(f["target"]) for f in self.aw._out(form, rel)]
        return list(dict.fromkeys(out))

    def on_fact(self, subj: str, rel: str, obj: str):
        """Новый факт про качество — нет ли того же у его противоположности? Тогда это сходство
        противоположностей: и горячее, и холодное может обжигать."""
        if rel.startswith("NOT_") or rel in ("OPPOSITE", "MEANS", "IS_A", "HAS_DEFINITION", "SIGNALS"):
            return
        q = self.quality(subj)
        if not q:
            return
        for o in (normalize(f["target"]) for f in self.aw._out(q, "OPPOSITE")):
            if normalize(obj) in self.quality_facts(o, rel):
                said = self.aw._say(f"и {self._neut(q)}, и {self._neut(o)}", rel, normalize(obj))
                self._notes.append(
                    f"Интересно: {said}, хотя {q} и {o} — противоположности. Значит, противоположности "
                    f"бывают похожи. Похоже, это общее у крайностей: и очень {self._neut(q)}, и очень {self._neut(o)}.")
                return

    def _decompose_now(self, subj: str, rel: str, gloss: str, text: str, method: str = "statement"):
        for s, r, o in self.decompose(subj, gloss, text):
            if (s, r, o) != (normalize(subj), rel, normalize(gloss)):
                try:
                    self._learn(s, r, o, text, method)
                except Exception:
                    pass
        self.core._last_statement = None

    # ═════════════ «X значит Y», «X — противоположность Y» ═════════════
    DEF_WHICH_RE = re.compile(rf"^\s*«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?([а-яё -]+?),\s*{WHICH}\s+(.+?)\s*[.!]?$",
                              re.IGNORECASE)

    def learn_statement(self, text: str) -> Optional[str]:
        t = text.strip()
        if "?" in t:
            return None
        # «Пингвин — это птица, которая не летает»: определение с уточнением
        m = self.DEF_WHICH_RE.match(t)
        if m:
            # по синтаксическому дереву: «который» относится к тому, с кем согласуется, а придаточное
            # читается как обычное предложение («похож на кошку» — сходство, а не признак «похожий»)
            reader = getattr(self.core, "_read_by_tree", None)
            saved = reader(t, method=self.method,
                           confidence=0.6 if self.method == "ai_teacher" else None) if callable(reader) else None
            if saved:
                self.core._last_statement = None
                self.core._note("learning", detail="definition")
                return "Поняла: " + "; ".join(self.core._fact_to_text(f) for f in saved) + "."
        if m and self.pos(m.group(1)) == "NOUN" and any(self.pos(x) == "NOUN" for x in m.group(2).split()):
            w = self.lemma(m.group(1))
            gloss = f"{m.group(2).strip()}, которая {m.group(3)}"
            facts = self.decompose(w, gloss, t)
            if facts:
                for s_, r_, o_ in facts:
                    self._learn(s_, r_, o_, t)
                self.core._last_statement = None
                self.core._note("learning", detail="definition")
                return "Поняла: " + "; ".join(self.core._fact_to_text({"source": s_, "relation": r_, "target": o_})
                                              for s_, r_, o_ in facts) + "."
        m = OPP_RE.match(t) or OPP2_RE.match(t)
        if m:
            pa = self.pos(m.group(1))
            pref = "ADJF" if pa in ("ADJF", "ADJS") else ("INFN" if pa in ("INFN", "VERB") else None)
            a, b = self.lemma(m.group(1), pref), self.lemma(m.group(2), pref)
            self._learn(a, "OPPOSITE", b, t)
            self._learn(b, "OPPOSITE", a, t)
            self.core._last_statement = None
            self.core._note("learning", detail="word_meaning")
            tail = f" Что {self._neut(a)}, то не {self._neut(b)}." if pref == "ADJF" else ""
            return f"Поняла: «{a}» и «{b}» — противоположности.{tail}"
        m = SYN2_RE.match(t)
        if m:
            a, b = self.lemma(m.group(1)), self.lemma(m.group(2))
            self._learn(a, "MEANS", b, t)
            self._learn(b, "MEANS", a, t)
            self.core._last_statement = None
            self.core._note("learning", detail="word_meaning")
            return f"Поняла: «{a}» и «{b}» значат одно и то же."
        m = MEANS_RE.match(t)
        if not m:
            return None
        word, gloss = m.group(1).lower(), m.group(2).strip()
        if len(gloss.split()) > 8:
            return None
        w = self.lemma(word)
        pos = self.pos(word)
        core_m = self.core_meaning(gloss)
        stronger = any(x in DEGREE for x in re.findall(r"[а-яё-]+", gloss.lower()))
        said = []
        if pos in ("NOUN",) and any(self.pos(x) == "NOUN" for x in gloss.split()):
            # «Щенок значит маленькая собака» — это определение понятия
            for s, r, o in self.decompose(w, gloss, t):
                self._learn(s, r, o, t)
            self._learn(w, "HAS_DEFINITION", gloss.lower(), t)
            said.append(f"«{w}» — это {gloss.lower()}")
        else:
            self._learn(w, "MEANS", core_m, t)
            if stronger:
                self._learn(w, "HAS_PROPERTY", "сильный", t)     # сильнее, чем просто «большой»
            said.append(f"«{w}» значит {gloss.lower()}")
        self.core._last_statement = None
        self.core._note("learning", detail="word_meaning")
        return "Поняла: " + "; ".join(said) + "."

    # ═════════════ Пользоваться значением ═════════════
    def meanings_of(self, word: str, depth: int = 3) -> List[str]:
        """Всё, что следует из слова по значению: огромный → [большой]; шагать → [идти]."""
        out, frontier = [], [normalize(word)]
        for _ in range(depth):
            nxt = []
            for w in frontier:
                for f in self.aw._out(w, "MEANS"):
                    m = self.core_meaning(normalize(f["target"]))
                    if m and m not in out and m != normalize(word):
                        out.append(m)
                        nxt.append(m)
            frontier = nxt
        return out

    def opposites(self, word: str) -> List[str]:
        w = normalize(word)
        out = [normalize(f["target"]) for f in self.aw._out(w, "OPPOSITE")]
        for m in self.meanings_of(w):
            out += [normalize(f["target"]) for f in self.aw._out(m, "OPPOSITE")]
        return list(dict.fromkeys(out))

    def entails(self, have: str, want: str) -> Optional[Tuple[bool, str]]:
        """Есть свойство/действие have — что это говорит о want? (да/нет, объяснение)."""
        h, w = normalize(have), normalize(want)
        if h == w:
            return None
        # действие с дополнением: «шагать по дороге» ↔ «идти»
        h_head = h.split()[0]
        w_head = w.split()[0]
        for m in self.meanings_of(h_head):
            if m == w or m.split()[0] == w_head and (len(w.split()) == 1 or h.split()[1:] == w.split()[1:]):
                return True, f"«{h_head}» значит «{m}»"
        for o in (normalize(f["target"]) for f in self.aw._out(h_head, "OPPOSITE")):
            if o == w_head:
                return False, f"«{h_head}» — противоположность «{o}»"
        for m in self.meanings_of(h_head):
            for o in (normalize(f["target"]) for f in self.aw._out(m, "OPPOSITE")):
                if o == w_head:
                    return False, f"«{h_head}» значит «{m}», а это противоположность «{o}»"
        return None

    def judge_by_meaning(self, subj: str, relation: str, obj: str) -> Optional[str]:
        """«Слон большой?» при «слон огромный» → да; «Лёд горячий?» при «лёд холодный» → нет."""
        if relation not in ("HAS_PROPERTY", "CAN_DO"):
            return None
        if relation == "HAS_PROPERTY" and " " not in obj:
            obj = ADJ_ALIAS.get(obj, self.lemma(obj, "ADJF"))   # «большая» → «большой»
        chain = [(subj, [subj])] + self.aw.ancestors(subj)
        # «Лёд холодный» + «Холодное может обжигать» → «Лёд может обжигать?» — да
        for node, path in chain:
            for f in self.aw._out(node, "HAS_PROPERTY"):
                prop = normalize(f["target"])
                q = self.quality(prop) or prop
                if obj in self.quality_facts(q, relation):
                    note = getattr(self.core, "_note", None)
                    if note:
                        note("meaning", [{"s": subj, "rel": relation, "o": obj, "verdict": True, "path": path}])
                    via = "" if node == subj else f" (ведь {subj} — это {node})"
                    return (f"Да: {self.aw._say(node, 'HAS_PROPERTY', prop)}{via}, а "
                            f"{self.aw._say(self._neut(q), relation, obj)}. Значит, "
                            f"{self.aw._say(subj, relation, obj)}.")
        for node, path in chain:
            for f in self.aw._out(node, relation):
                have = normalize(f["target"])
                r = self.entails(have, obj)
                if r is None:
                    continue
                verdict, why = r
                note = getattr(self.core, "_note", None)
                if note:
                    note("meaning", [{"s": subj, "rel": relation, "o": obj, "verdict": verdict, "path": path}])
                known = self.aw._say(node, relation, have)
                via = "" if node == subj else f" (ведь {subj} — это {node})"
                return (("Да" if verdict else "Нет") + f": {known}{via}, а {why}. Значит, "
                        f"{self.aw._say(subj, relation, obj, verdict)}.")
        return None

    def _holders(self, prop: str) -> List[str]:
        return [normalize(f["source"]) for f in self.aw._in(prop, "HAS_PROPERTY")][:3]

    # ═════════════ Вопросы о словах ═════════════
    SIM_RE = re.compile(r"^\s*(?:а\s+)?(?:чем\s+похожи|что\s+общего\s+(?:у|между))\s+«?([а-яё-]+)»?\s+и\s+"
                        r"«?([а-яё-]+)»?\s*\??$", re.IGNORECASE)

    # ─── вопросы «да/нет» о словах ───────────────────────────────
    YN_SYN = re.compile(r"^\s*«?([а-яё-]+)»?\s+и\s+«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?(?:синонимы|"
                        r"(?:значат|обозначают|означают)\s+одно\s+и\s+то\s+же)\s*\?$", re.IGNORECASE)
    YN_OPP = re.compile(r"^\s*«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?(?:противоположность|антоним|"
                        r"противоположно)\s+(?:слов[ау]\s+)?«?([а-яё-]+)»?\s*\?$", re.IGNORECASE)
    YN_MEAN = re.compile(r"^\s*«?([а-яё-]+)»?\s*(?:—|-|–)?\s*(?:это\s+)?(?:значит|означает)\s+(.+?)\s*\?$",
                         re.IGNORECASE)

    def yes_no(self, text: str) -> Optional[str]:
        """«Прыжок и скачок — синонимы?», «Близко — противоположность далеко?», «Огромный значит большой?»."""
        t = text.strip()
        m = self.YN_SYN.match(t)
        if m:
            a, b = self.lemma(m.group(1)), self.lemma(m.group(2))
            if b in self.meanings_of(a) or a in self.meanings_of(b):
                return f"Да: «{a}» и «{b}» значат одно и то же."
            if self.aw._has(a, "OPPOSITE", b):
                return f"Нет: «{a}» и «{b}» — противоположности."
            return None
        m = self.YN_OPP.match(t)
        if m:
            pa = self.pos(m.group(1))
            pref = "ADJF" if pa in ("ADJF", "ADJS") else ("INFN" if pa in ("INFN", "VERB") else None)
            a, b = self.lemma(m.group(1), pref), self.lemma(m.group(2), pref)
            if b in self.opposites(a):
                return f"Да: «{a}» — противоположность «{b}»."
            if b in self.meanings_of(a) or a in self.meanings_of(b):
                return f"Нет: «{a}» и «{b}» значат одно и то же."
            return None
        m = self.YN_MEAN.match(t)
        if m:
            a, b = self.lemma(m.group(1)), self.core_meaning(m.group(2))
            means = self.meanings_of(a)
            if b in means:
                return f"Да: «{a}» значит «{b}»."
            if b in self.opposites(a):
                return f"Нет: «{a}» — противоположность «{b}»."
        return None

    def similarity(self, a_word: str, b_word: str) -> str:
        pa = self.pos(a_word)
        pref = "ADJF" if pa in ("ADJF", "ADJS", "COMP") or self.quality(self.lemma(a_word, "ADJF")) else None
        a, b = self.lemma(a_word, pref), self.lemma(b_word, pref)
        qa, qb = self.quality(a) or a, self.quality(b) or b
        aw = self.aw
        shared = []
        for rel in ("CAN_DO", "HAS_PROPERTY", "IS_A", "LOCATED_IN", "USED_FOR"):
            fa = set(self.quality_facts(qa, rel)) if qa != a or self.quality(a) else {normalize(f["target"]) for f in aw._out(a, rel)}
            fb = set(self.quality_facts(qb, rel)) if qb != b or self.quality(b) else {normalize(f["target"]) for f in aw._out(b, rel)}
            shared += [(rel, o) for o in sorted(fa & fb)]
        opposite = aw._has(qa, "OPPOSITE", qb)
        self.core._note("meaning")
        head = f"«{qa.capitalize()}» и «{qb}» — противоположности, " if opposite else ""
        if not shared:
            return head + ("но общего у них я пока не знаю." if opposite else
                           f"Не знаю, чем похожи {a} и {b}. Расскажешь?")
        names = (f"и {self._neut(qa)}, и {self._neut(qb)}" if opposite else f"и {a}, и {b}")
        common = "; ".join(aw._say(names, rel, o) for rel, o in shared[:3])
        tail = (f" Похоже, это общее у крайностей: и очень {self._neut(qa)}, и очень {self._neut(qb)}."
                if opposite else "")
        return (head + "но у них есть общее: " if opposite else "Общее у них: ") + common + "." + tail

    def question(self, text: str) -> Optional[str]:
        t = text.strip()
        yn = self.yes_no(t)
        if yn:
            self.core._note("meaning")
            return yn
        m = self.SIM_RE.match(t)
        if m:
            return self.similarity(m.group(1), m.group(2))
        m = ASK_EXAMPLE_RE.match(t)
        if m:
            return self.example(m.group(1))
        m = ASK_OPP_RE.match(t)
        if m:
            w = self.lemma(m.group(1))
            opp = self.opposites(w)
            self.core._note("meaning")
            if opp:
                return f"Противоположность слова «{w}» — «{opp[0]}»."
            return f"Не знаю, что противоположно слову «{w}». Скажешь?"
        m = ASK_SYN_RE.match(t)
        if m:
            w = self.lemma(m.group(1) or m.group(2))
            syn = self.meanings_of(w) + [normalize(f["source"]) for f in self.aw._in(w, "MEANS")]
            self.core._note("meaning")
            if syn:
                return f"«{w.capitalize()}» можно сказать по-другому: «{syn[0]}»."
            return f"Не знаю другого слова для «{w}». Подскажешь?"
        m = ASK_MEAN_RE.match(t)
        if m:
            return self.explain(m.group(1))
        # «Что такое щенок?» — если у слова есть определение, объясняю смысл, а не перечисляю факты
        m = WHAT_IS_RE.match(t)
        if m:
            w = self.lemma(m.group(1), "NOUN")
            has_def = self.aw._out(w, "HAS_DEFINITION") or any(" " in normalize(f["target"])
                                                               for f in self.aw._out(w, "IS_A"))
            if has_def:
                return self.explain(w)
        return None

    def explain(self, word: str) -> Optional[str]:
        w = self.lemma(word)
        aw = self.aw
        parts = []
        defs = [normalize(f["target"]) for f in aw._out(w, "HAS_DEFINITION")]
        cats = [normalize(f["target"]) for f in aw._out(w, "IS_A")]
        long_cat = next((c for c in cats if " " in c), None)
        if defs:
            parts.append(f"«{w.capitalize()}» — это {defs[0]}.")
        elif long_cat:
            parts.append(f"«{w.capitalize()}» — это {long_cat}.")
        elif cats:
            props = [normalize(f["target"]) for f in aw._out(w, "HAS_PROPERTY")][:2]
            parts.append(f"«{w.capitalize()}» — это {(' '.join(self._agree(p, cats[0]) for p in props) + ' ') if props else ''}"
                         f"{cats[0]}.")
        means = self.meanings_of(w)
        if means:
            strong = aw._has(w, "HAS_PROPERTY", "сильный")
            parts.append(f"«{w.capitalize()}» значит {'очень ' if strong and ' ' not in means[0] else ''}{means[0]}.")
        syn = [normalize(f["source"]) for f in aw._in(w, "MEANS") if normalize(f["source"]) != w]
        if syn:
            parts.append(f"Так же можно сказать «{syn[0]}».")
        opp = self.opposites(w)
        if opp:
            parts.append(f"Противоположное слово — «{opp[0]}».")
        if not parts:
            return None
        ex = self._example_sentence(w)
        if ex:
            parts.append(f"Например: {ex}")
        self.core._note("meaning")
        return " ".join(parts)

    def _agree(self, adj: str, noun: str) -> str:
        try:
            return self.u.sem.r.adj(adj, noun)
        except Exception:
            return adj

    def _neut(self, adj: str) -> str:
        p = next((x for x in (self.morph.parse(adj) if self.morph else []) if x.tag.POS == "ADJF"), None)
        f = p.inflect({"neut", "sing", "nomn"}) if p else None
        return f.word if f else adj

    def _example_sentence(self, w: str) -> Optional[str]:
        """Предложение со словом — из того, что я про него знаю (своё или унаследованное),
        а не шаблон: значит, я понимаю, как этим словом пользоваться."""
        aw, r = self.aw, self.u.sem.r
        pos = self.pos(w)
        if pos in ("ADJF", "ADJS"):
            holders = self._holders(w)
            if holders:
                return f"«{r.cap(holders[0])} — {self._agree(w, holders[0])}»."
            return None
        if pos in ("INFN", "VERB"):
            doers = [normalize(f["source"]) for f in aw._in(w, "CAN_DO")]
            if doers:
                return f"«{r.cap(doers[0])} {r.verb(w)}»."
            return None
        # существительное: своё действие или признак, иначе — унаследованное от категории
        for rel in ("CAN_DO", "LOCATED_IN"):
            own = [normalize(f["target"]) for f in aw._out(w, rel)]
            if own:
                return f"«{r.cap(aw._say(w, rel, own[0]))}»."
        for parent, path in aw.ancestors(w)[:3]:
            for rel in ("CAN_DO", "LOCATED_IN"):
                inh = [normalize(f["target"]) for f in aw._out(parent, rel)
                       if not aw._has(w, "NOT_" + rel, normalize(f["target"]))]
                if inh:
                    return (f"«{r.cap(aw._say(w, rel, inh[0]))}» — ведь {w} это {parent}, "
                            f"а {aw._say(parent, rel, inh[0])}.")
        own = [normalize(f["target"]) for f in aw._out(w, "HAS_PROPERTY")]
        if own:
            return f"«{r.cap(aw._say(w, 'HAS_PROPERTY', own[0]))}»."
        return None

    def example(self, word: str) -> str:
        w = self.lemma(word)
        self.core._note("meaning")
        ex = self._example_sentence(w)
        if ex:
            return ex.strip("«»").rstrip(".»") + "." if not ex.startswith("«") else ex.replace("«", "", 1).replace("»", "", 1)
        return f"Я пока мало знаю про «{w}», чтобы придумать предложение. Расскажи, что это?"
