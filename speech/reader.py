"""Чтение утверждений по синтаксическому дереву: предложение → факты (кто — отношение — что).

Это общий механизм вместо шаблонов под каждую форму фразы. Он смотрит не на слова подряд,
а на РОЛИ в дереве (speech/syntax.py): подлежащее, сказуемое, дополнение, придаточное,
однородные члены. Поэтому одно правило работает для «Кит — млекопитающее», «Киты — это
большие млекопитающие» и «Лапа и крыло — это части тела».

Что умеет:
  именное сказуемое   «X — это Y» → IS_A;  «X большой» → HAS_PROPERTY
  часть целого        «X — часть Y» → PART_OF (а не «X — это часть»)
  сходство            «X похож на Y» → SIMILAR_TO
  назначение          «X нужен для Y», «X нужен, чтобы Y» → USED_FOR
  обычно / часто      «X обычно большой» → признак;  «X часто / иногда большой» → CAN_BE (бывает)
  умения              «X может / умеет Z» → CAN_DO;  «X может быть Y» → CAN_BE
  место               «X живёт / находится / растёт в Y» → LOCATED_IN (по каждому из «Y или Z»)
  обладание           «у X есть Y», «X имеет Y», «стены дома» → HAS
  однородные          «A и B — …», «… Y или Z» → по факту на каждого
  придаточное         «X — это Y, который Z» → факт о X и из придаточного;
                      «X — место, где Б растёт» → Б находится в X
  отрицание           «не» при сказуемом → NOT_…

Чего не понял — не выдумывает: возвращает пустой список, и фраза идёт старым путём.
"""
from typing import Dict, List, Optional, Tuple

from speech import syntax

Fact = Tuple[str, str, str]          # (кто, отношение, что); отрицание — приставкой NOT_

LOC_VERBS = {"жить", "находиться", "обитать", "расти", "водиться", "лежать", "стоять", "висеть", "сидеть",
             "спать", "отдыхать", "прятаться", "бывать", "плавать", "гнездиться"}
COPULA_WORDS = {"это", "является", "есть", "являться"}
SKIP_RELS = {"punct", "cc", "case", "mark", "cop", "expl", "discourse", "fixed", "flat", "dep"}
TYPICAL = {"обычно": "", "как правило": "", "часто": "CAN_BE", "иногда": "CAN_BE", "бывает": "CAN_BE"}
PRONOUNS = {"он", "она", "оно", "они", "это", "этот", "эта", "эти", "то", "всё", "все", "что", "кто",
            "который", "которая", "которое", "которые", "я", "ты", "мы", "вы"}
PRONOUN_ADJ = {"весь", "такой", "этот", "тот", "свой", "сам", "самый", "который", "какой", "каждый", "любой",
               "иной", "другой", "мой", "твой", "наш", "ваш", "его", "её", "их"}
RELATIVE = {"который", "которая", "которое", "которые", "которой", "которого", "котором", "которым",
            "которую", "которых", "которыми"}


class Reader:
    def __init__(self, morph):
        self.morph = morph

    # ─── морфология ───
    def _p(self, word: str, prefer=("NOUN",)):
        ps = self.morph.parse(word.lower())
        for pos in prefer:
            for p in ps:
                if p.tag.POS == pos:
                    return p
        return ps[0]

    def lemma(self, word: str, prefer=("NOUN",)) -> str:
        return self._p(word, prefer).normal_form

    def adj(self, word: str) -> str:
        from speech.frames import ADJ_ALIAS
        p = self._p(word, ("ADJF", "ADJS", "PRTF", "PRTS", "NOUN"))
        if p.tag.POS in ("PRTF", "PRTS"):          # «связаны» → «связанный», а не «связать»
            full = p.inflect({"PRTF", "masc", "sing", "nomn"})
            return full.word if full else p.normal_form
        return ADJ_ALIAS.get(p.normal_form, p.normal_form)

    def pos(self, word: str) -> str:
        return str(self.morph.parse(word.lower())[0].tag.POS or "")

    # ─── дерево ───
    def read(self, text: str) -> List[Fact]:
        toks = syntax.parse(text)
        if not toks:
            return []
        self._repair(toks)
        self.t = {x.id: x for x in toks}
        self.kids: Dict[int, List] = {}
        for x in toks:
            self.kids.setdefault(x.head, []).append(x)
        roots = self.kids.get(0, [])
        if len(roots) != 1:
            return []
        facts: List[Fact] = []
        self._clause(roots[0], None, facts)
        out, seen = [], set()
        for f in facts:
            if f[0] and f[2] and f[0] != f[2] and f not in seen:
                seen.add(f)
                out.append(f)
        return out

    def _repair(self, toks):
        """Сеть учили на новостях, где «X — Y» почти всегда с тире. В детском «Кит рыба?», «Крыло часть
        тела» она принимает первое существительное за определение. Поправка по морфологии: существительное
        в именительном, у которого нет прочтения прилагательным, определением быть не может — это подлежащее."""
        for t in toks:
            if t.head == t.id:                       # петля вместо корня
                t.head, t.rel = 0, "root"
        if not any(t.head == 0 for t in toks):
            # корня нет совсем (слова указывают друг на друга по кругу) — сказуемое назначаю сама:
            # глагол, а без глагола — второе слово «X Y» («Хвост часть тела»: часть — сказуемое)
            words = [t for t in toks if t.rel != "punct"]
            verbs = [t for t in words if any(p.tag.POS in ("VERB", "INFN") for p in self.morph.parse(t.text)[:2])]
            if verbs:
                root = verbs[0]
            elif len(words) >= 2:
                root = words[1]
            elif words:
                root = words[0]
            else:
                return
            root.head, root.rel = 0, "root"
            for t in words:
                if t is not root and t.head == root.id and t.id < root.id and t.rel in ("amod", "obj", "nmod"):
                    t.rel = "nsubj"
            for t in toks:
                if t.rel == "punct":
                    t.head = root.id
        if not any(t.head == 0 for t in toks):
            return
        for t in toks:
            if t.rel == "amod" and t.head > t.id:
                ps = self.morph.parse(t.text.lower())
                if not any(p.tag.POS in ("ADJF", "PRTF", "NUMR", "NPRO") for p in ps) and \
                        any(p.tag.POS == "NOUN" and p.tag.case == "nomn" for p in ps):
                    head = next((x for x in toks if x.id == t.head), None)
                    if head is not None and head.head == 0:
                        t.rel = "nsubj"

    def ch(self, tok, *rels):
        return [k for k in self.kids.get(tok.id, []) if k.rel in rels]

    def has_word(self, tok, words) -> bool:
        return any(k.text.lower() in words for k in self.kids.get(tok.id, []))

    def negated(self, tok) -> bool:
        return any(k.text.lower() == "не" for k in self.kids.get(tok.id, []))

    def conj(self, tok) -> list:
        """Сам член и его однородные: «дереве или земле», «лапа и крыло»."""
        out = [tok]
        for k in self.ch(tok, "conj"):
            out.extend(self.conj(k))
        return out

    def phrase(self, tok, genitive: bool = True) -> str:
        """Существительное с определениями, как в тексте: «мягкое покрытие», «изменение положения тела»."""
        words = [tok] + [k for k in self.ch(tok, "amod") if not self.ch(k, "conj")]
        if genitive:
            for k in self.ch(tok, "nmod"):
                if not self.ch(k, "case") and self._p(k.text).tag.case == "gent":
                    words.append(k)
                    words += [m for m in self.ch(k, "amod")]
                    words += [m for m in self.ch(k, "nmod") if not self.ch(m, "case")]
        return " ".join(w.text.lower() for w in sorted(words, key=lambda x: x.id))

    def subject_name(self, tok) -> str:
        """Подлежащее в начальной форме; с определением — как сказано: «материнское тепло».
        Подлежащее стоит в именительном: «белка» — это белка, а не «белок» в родительном."""
        ps = self.morph.parse(tok.text.lower())
        p = next((x for x in ps if x.tag.POS == "NOUN" and x.tag.case == "nomn"), None) or self._p(tok.text)
        mods = [k for k in self.ch(tok, "amod") if self.pos(k.text) in ("ADJF", "PRTF")]
        if mods and p.tag.number == "sing" and p.tag.case == "nomn":
            return self.phrase(tok, genitive=False)
        return p.normal_form

    def verb_phrase(self, v) -> str:
        """Действие с тем, на что оно направлено: «ловить мышей», «длиться вечно», «помогать балансировать»."""
        words = [v]
        for k in self.kids.get(v.id, []):
            if k.rel == "advmod" and k.text.lower() not in ("не",) and k.text.lower() not in TYPICAL:
                words.append(k)
            elif k.rel in ("xcomp",) and self.pos(k.text) == "INFN":
                words.append(k)
        objs = sorted(self.ch(v, "obj", "obl"), key=lambda x: x.id)[:1]
        for o in objs:
            words += [o] + self.ch(o, "case") + [m for m in self.ch(o, "amod")]
            words += [m for m in self.ch(o, "nmod") if not self.ch(m, "case")]
        return " ".join(w.text.lower() for w in sorted(words, key=lambda x: x.id))

    def noun(self, tok) -> str:
        return self.lemma(tok.text, ("NOUN",))

    def adverb(self, tok) -> Optional[str]:
        for k in self.ch(tok, "advmod", "parataxis"):
            w = k.text.lower()
            if w in TYPICAL:
                return w
        return None

    def subjects(self, pred, given: Optional[str]) -> List[str]:
        if given:
            return [given]
        out = []
        for s in self.ch(pred, "nsubj", "nsubj:pass"):
            for x in self.conj(s):
                w = x.text.lower()
                if w in RELATIVE:
                    continue
                if w in PRONOUNS:
                    return []        # «он», «это» — неизвестно, о ком; пусть решает старый путь
                out.append(self.subject_name(x))
        return out

    # ─── предложение ───
    def _clause(self, pred, given_subj: Optional[str], facts: List[Fact]):
        subjects = self.subjects(pred, given_subj)
        neg = self.negated(pred)
        pos = self.pos(pred.text)
        word = pred.text.lower()
        lem = self.lemma(pred.text, ("VERB", "INFN", "ADJS", "ADJF", "NOUN", "PRTS"))

        def add(rel, obj, s_list=None, negate=None):
            n = neg if negate is None else negate
            for s in (s_list or subjects):
                facts.append((s, ("NOT_" + rel) if n else rel, obj))

        # обладание через родительный: «Стены дома крепкие» → у дома есть стены
        for s in self.ch(pred, "nsubj"):
            for owner in self.ch(s, "nmod"):
                if not self.ch(owner, "case") and self._p(owner.text).tag.case == "gent":
                    facts.append((self.noun(owner), "HAS", self.noun(s)))
                    subjects = []       # «стены крепкие» вообще — неправда; про стены дома — не про все стены

        typical = self.adverb(pred)
        if subjects:
            verbish = pos in ("VERB", "INFN") or lem in ("мочь", "уметь")
            if not verbish:
                self._nominal(pred, subjects, neg, typical, add)
            else:
                self._verbal(pred, lem, subjects, neg, add)

        # придаточные «который / где»: при имени в этой клаузе
        subj_toks = [x for s_ in self.ch(pred, "nsubj", "nsubj:pass") for x in self.conj(s_)]
        for node in [pred] + [k for k in self.kids.get(pred.id, [])]:
            for rc in self.ch(node, "acl:relcl", "acl"):
                anchor = self._anchor(rc, node, pred, subjects, subj_toks)
                if anchor:
                    self._relative(rc, anchor, facts)
        # «X — Y, Z» как продолжение («… и умеет плавать»): однородные сказуемые с тем же подлежащим
        for k in self.ch(pred, "conj"):
            if not self.ch(k, "nsubj") and subjects and self.pos(k.text) in ("VERB", "ADJS", "ADJF", "NOUN"):
                if self.pos(pred.text) in ("VERB", "INFN") or self.pos(k.text) in ("VERB",):
                    for s in subjects:
                        self._clause(k, s, facts)

    def _nominal(self, pred, subjects, neg, typical, add):
        """Именное сказуемое: «X — это Y», «X большой», «X — часть Y», «X похож на Y»."""
        for item in self.conj(pred):
            p = self._p(item.text, ("NOUN", "ADJF", "ADJS", "PRTS"))
            pos, lem = p.tag.POS, p.normal_form
            if lem in ("часть", "кусок", "деталь") and pos == "NOUN":
                whole = [m for m in self.ch(item, "nmod") if not self.ch(m, "case")]
                if whole:
                    add("PART_OF", self.noun(whole[0]))
                    continue
            if lem in ("похожий", "похож"):
                for o in self.ch(item, "obl"):
                    if self.has_word(o, {"на"}):
                        add("SIMILAR_TO", self.noun(o))
                continue
            if lem in ("нужный", "нужен", "предназначенный", "предназначить"):
                for o in self.ch(item, "obl"):
                    if self.has_word(o, {"для"}):
                        add("USED_FOR", self.noun(o))
                for x in self.ch(item, "advcl", "xcomp", "ccomp"):
                    if x.text.lower().endswith(("ть", "ться", "ти", "чь")):
                        objs = self.ch(x, "obj")
                        add("USED_FOR", " ".join([x.text.lower()] + [o.text.lower() for o in objs[:1]]))
                continue
            if lem in PRONOUN_ADJ:
                continue              # «всё, что…», «такой» — не признак
            if pos in ("ADJF", "ADJS", "PRTF", "PRTS"):
                rel = "CAN_BE" if typical and TYPICAL[typical] else "HAS_PROPERTY"
                add(rel, self.adj(item.text))
            elif pos == "NOUN":
                if typical and TYPICAL[typical]:
                    continue          # «X часто Y» про род — не берём
                add("IS_A", self.phrase(item))

    def _verbal(self, pred, lem, subjects, neg, add):
        """Глагольное сказуемое: умения, место, обладание, «может быть»."""
        if lem in ("мочь", "уметь"):
            for x in self.ch(pred, "xcomp", "obj"):
                for v in self.conj(x):
                    vl = v.text.lower()
                    if any(c.text.lower() == "быть" for c in self.ch(x, "cop")):   # «может быть большим или маленьким»
                        add("CAN_BE", self.adj(v.text))
                        continue
                    if vl == "быть":
                        for a in self.ch(v, "obl", "xcomp", "amod", "nmod"):
                            for aa in self.conj(a):
                                p = self._p(aa.text, ("ADJF", "NOUN"))
                                add("CAN_BE", p.normal_form)
                        continue
                    if not vl.endswith(("ть", "ться", "ти", "чь", "тись")):
                        continue
                    add("CAN_DO", self.verb_phrase(v))
            return
        if lem in ("быть", "есть") or pred.text.lower() == "есть":
            owners = [o for o in self.ch(pred, "obl", "nmod") if self.has_word(o, {"у"})]
            for o in owners:                       # «У птицы есть клюв» → птица HAS клюв
                for x in self.conj(o):
                    for s_ in subjects:
                        add("HAS", s_, s_list=[self.noun(x)])
            return
        if lem == "являться":
            for o in self.ch(pred, "xcomp", "obj", "obl"):
                for x in self.conj(o):
                    if self.pos(x.text) == "NOUN":
                        nom = self._p(x.text).inflect({"nomn"})
                        mods = [self._p(m.text, ("ADJF",)).inflect({"nomn"}) for m in self.ch(x, "amod")]
                        word = " ".join([m.word for m in mods if m] + [nom.word if nom else self.noun(x)])
                        add("IS_A", word)
            return
        if lem == "иметь":
            for o in self.ch(pred, "obj"):
                for x in self.conj(o):
                    add("HAS", self.noun(x))
            return
        if lem in ("предназначить", "предназначенный", "служить"):
            for o in self.ch(pred, "obl"):
                if self.has_word(o, {"для"}):
                    add("USED_FOR", self.noun(o))
            return
        if lem in LOC_VERBS:
            located = False
            for o in self.ch(pred, "obl"):
                if self.has_word(o, {"в", "во", "на", "под", "у", "среди"}):
                    for x in self.conj(o):
                        add("LOCATED_IN", self.noun(x))
                        located = True
            if located:
                return
        # прочие глаголы настоящего времени — умение/свойство действия: «мама заботится о детёнышах»
        p = self._p(pred.text, ("VERB",))
        if p.tag.POS == "VERB" and p.tag.tense == "pres":
            rest = self.verb_phrase(pred).split(" ")
            rest = [w for w in rest if w != pred.text.lower()]
            add("CAN_DO", " ".join([p.normal_form] + rest))

    def _agrees(self, pron, noun_tok) -> bool:
        """«который» согласуется с тем, к кому относится: родом и числом."""
        a = self.morph.parse(pron.text.lower())[0].tag
        b = self._p(noun_tok.text).tag
        if a.number and b.number and a.number != b.number:
            return False
        if a.number == "sing" and a.gender and b.gender and a.gender != b.gender:
            return False
        return True

    def _anchor(self, rc, node, pred, subjects, subj_toks) -> Optional[str]:
        """К кому относится придаточное. В «X — это Y, который…» — к X (Y лишь его род);
        если «который» не согласуется с ближайшим словом — к подлежащему («Хвост — часть животного,
        который помогает…»: «который» мужского рода — это хвост, а не животное)."""
        pron = [k for k in self.kids.get(rc.id, []) if k.text.lower() in RELATIVE]
        own = node if node is not pred else None
        if pron and own is not None and not self._agrees(pron[0], own):
            for t in subj_toks:
                if self._agrees(pron[0], t):
                    return self.subject_name(t)
            return None
        if node is pred or own is None:
            return subjects[0] if subjects else None
        return self.noun(node)

    def _relative(self, rc, anchor: str, facts: List[Fact]):
        """Придаточное при имени: «…, который похож на кошку», «…, где птенец растёт»."""
        rel_words = [k for k in self.kids.get(rc.id, []) if k.text.lower() in RELATIVE]
        if any(k.text.lower() == "где" for k in self.kids.get(rc.id, [])):
            subj = self.subjects(rc, None)
            lem = self.lemma(rc.text, ("VERB", "INFN"))
            if subj and (lem in LOC_VERBS or self.pos(rc.text) == "VERB"):
                for s in subj:
                    facts.append((s, "LOCATED_IN", anchor))
                for k in self.ch(rc, "conj"):          # «где птенец растёт и отдыхает»
                    pass
            return
        if rel_words and rel_words[0].rel in ("nsubj", "nsubj:pass"):
            self._clause(rc, anchor, facts)        # «который похож на кошку» = «X похож на кошку»
        # «который оторвали», «которой она летает» — смысл не о подлежащем X; молчим
