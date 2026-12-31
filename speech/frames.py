# echo_core/frames.py
"""
Frames — общий грамматический разбор фразы в смысл (и обратно: смысл → фраза).

Вместо десятков шаблонов под конкретные формулировки («как дела», «что ты знаешь обо мне»,
«кто такой X») — одно правило для любой фразы. Морфология (pymorphy3) даёт части речи,
падежи, лица и времена; из них собирается смысловая рамка:

    кто/что (подлежащее) — что делает / какой (сказуемое) — кого/что (дополнение)
    + кому (экспериенцер: «мне нравится», «мне грустно»)
    + где / когда / почему / о чём / с кем / у кого (обстоятельства)
    + отрицание, время глагола, вопрос это или утверждение, на какое место вопрос

Ссылки разрешаются с точки зрения Эхо: «я» — говорящий, «ты» — сама Эхо,
«он/она» — тема разговора, имена — знакомые люди.

Обратная сторона — Realizer: смысл → предложение по-русски с согласованием и
правильным «я/ты/он», без заготовленных фраз.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)?|[—–]|[?!.,;:]")

SPEAKER_WORDS = {"я", "меня", "мне", "мной", "мною"}
SPEAKER_POSS = {"мой", "моя", "моё", "мое", "мои", "моего", "моей", "моему", "моим", "моих", "мою", "моём"}
SELF_WORDS = {"ты", "тебя", "тебе", "тобой", "тобою"}
SELF_POSS = {"твой", "твоя", "твоё", "твое", "твои", "твоего", "твоей", "твоему", "твоим", "твоих", "твою"}
THIRD = {"он": "masc", "она": "femn", "оно": "neut", "они": "plur", "его": "masc", "её": "femn", "ее": "femn",
         "ему": "masc", "ей": "femn", "им": "plur", "их": "plur", "него": "masc", "неё": "femn", "нее": "femn",
         "нему": "masc", "ней": "femn", "ним": "masc", "них": "plur", "нём": "masc", "нем": "masc"}
WH = {"кто": "кто", "кого": "кто", "кому": "кто", "кем": "кто", "что": "что", "чего": "что", "чем": "что",
      "чему": "что", "какой": "какой", "какая": "какой", "какое": "какой", "какие": "какой", "каков": "какой",
      "где": "где", "куда": "где", "откуда": "откуда", "когда": "когда", "почему": "почему", "отчего": "почему",
      "зачем": "зачем", "как": "как", "сколько": "сколько", "чей": "чей", "чья": "чей", "чьё": "чей", "чьи": "чей"}
TIME_WORDS = {"вчера", "сегодня", "позавчера", "завтра", "утром", "вечером", "днём", "днем", "ночью", "недавно",
              "сейчас", "давно", "раньше", "теперь", "всегда", "иногда", "часто", "обычно"}
DEGREE = {"очень", "так", "слишком", "немного", "чуть", "совсем", "уже", "ещё", "еще", "тоже", "также", "снова",
          "опять", "просто", "вообще", "правда", "ну", "а", "и", "же", "вот", "ведь", "даже", "только", "сильно"}
PREP_ROLE = {  # предлог + падеж → роль обстоятельства
    ("в", "loct"): "place", ("на", "loct"): "place", ("во", "loct"): "place", ("при", "loct"): "cause",
    ("в", "accs"): "goal", ("на", "accs"): "goal", ("во", "accs"): "goal", ("под", "accs"): "goal",
    ("под", "ablt"): "place", ("над", "ablt"): "place", ("за", "ablt"): "place", ("перед", "ablt"): "place",
    ("у", "gent"): "owner", ("от", "gent"): "cause", ("из-за", "gent"): "cause", ("из", "gent"): "source",
    ("о", "loct"): "about", ("об", "loct"): "about", ("обо", "loct"): "about", ("про", "accs"): "about",
    ("с", "ablt"): "with", ("со", "ablt"): "with", ("к", "datv"): "goal", ("ко", "datv"): "goal",
    ("для", "gent"): "for", ("без", "gent"): "without", ("около", "gent"): "place", ("возле", "gent"): "place",
    ("по", "datv"): "path", ("через", "accs"): "path",
}
COPULA_VERBS = {"быть", "являться", "становиться", "стать", "оказаться", "казаться"}
ADJ_ALIAS = {"больший": "большой"}


@dataclass
class Ref:
    """Участник смысла: кто или что."""
    kind: str                    # speaker | self | third | person | thing | wh | clause
    lemma: str = ""
    surface: str = ""
    number: str = "sing"
    gender: str = ""
    case: str = ""
    mods: List[str] = field(default_factory=list)     # прилагательные-определения (леммы)
    mods_negated: List[bool] = field(default_factory=list)  # отрицание относится к конкретному определению
    owner: Optional[str] = None  # speaker | self | lemma владельца
    anim: bool = False
    name: bool = False
    cases: set = field(default_factory=set)   # все возможные падежи формы — выбор по согласованию
    pos: int = -1

    def __repr__(self):
        m = ("+" + ",".join(self.mods)) if self.mods else ""
        o = f"@{self.owner}" if self.owner else ""
        return f"{self.kind}:{self.lemma or self.surface}{m}{o}"


@dataclass
class Frame:
    act: str = "statement"       # statement | question | command
    wh: Optional[str] = None     # кто/что/какой/где/когда/почему/как/сколько/… или "ли" (да/нет)
    wh_role: Optional[str] = None  # на чьё место вопрос: subj/obj/pred/place/time/cause/manner/count/property
    wh_target: Optional[Ref] = None  # предмет, признак которого запрашивается («какой чай?»)
    mood: str = "indicative"  # indicative | conditional; «бы» не превращает гипотезу в факт
    modal_particles: List[str] = field(default_factory=list)
    operators: List[Dict] = field(default_factory=list)  # модальность и отрицание с явной областью действия
    demonstratives: List[Tuple[str, int]] = field(default_factory=list)  # указательные формы и позиции в реплике
    neg: bool = False
    negation_scopes: List[Dict] = field(default_factory=list)  # отрицания, привязанные к синтаксическим носителям
    pred: str = ""               # лемма сказуемого (глагол, прилагательное, слово состояния)
    pred_pos: str = ""
    pred_word: str = ""
    tense: str = ""              # past/pres/futr/""
    person: str = ""             # 1per/2per/3per
    copula: bool = False         # «X — это Y», «X был Y»
    subj: Optional[Ref] = None
    obj: Optional[Ref] = None
    nominal: Optional[Ref] = None   # именная часть: «кит — млекопитающее»
    nominal_properties: List[Tuple[str, bool]] = field(default_factory=list)  # несколько свойств: «кошка пушистая и ласковая»
    experiencer: Optional[Ref] = None  # «мне нравится», «мне грустно»
    xcomp: str = ""              # инфинитив при глаголе: «умеет плавать», «хочу спать»
    adj: Dict[str, Ref] = field(default_factory=dict)   # совместимость со старыми потребителями
    adjuncts: List[Tuple[str, str, Optional[Ref], Ref]] = field(default_factory=list)  # все предложные группы: роль, предлог, опорный объект, дополнение
    time: Optional[str] = None
    degree: List[str] = field(default_factory=list)
    sub: Dict[str, "Frame"] = field(default_factory=dict)   # cause / condition / purpose / then
    others: List[Ref] = field(default_factory=list)        # прочие участники (не попавшие в роли)
    deictic: bool = False        # «Это …» в начале: указание на присутствующего
    raw: str = ""
    source_context: str = ""  # исходный контекст для анафорических/причинных продолжений
    discourse_event: Optional[Dict] = None  # событие, на которое ссылается указательное «так»
    discourse_place: Optional[Ref] = None  # восстановленное место для «там/сюда/туда»
    words: List[str] = field(default_factory=list)
    morphology: List[Dict] = field(default_factory=list)  # все кандидаты pymorphy3, не только выбранный разбор

    def __repr__(self):
        bits = [self.act, f"wh={self.wh}/{self.wh_role}" if self.wh else "", "НЕ" if self.neg else "",
                f"subj={self.subj}", f"pred={self.pred}({self.pred_pos},{self.tense},{self.person})",
                f"obj={self.obj}" if self.obj else "", f"nom={self.nominal}" if self.nominal else "",
                f"exp={self.experiencer}" if self.experiencer else "", f"xcomp={self.xcomp}" if self.xcomp else "",
                f"adj={self.adj}" if self.adj else "", f"adjuncts={self.adjuncts}" if self.adjuncts else "", f"time={self.time}" if self.time else "",
                f"sub={list(self.sub)}" if self.sub else ""]
        return "Frame(" + " ".join(b for b in bits if b) + ")"


class Parser:
    def __init__(self, morph, known_names=None):
        self.morph = morph
        self.known_names = known_names or (lambda: set())

    # ─── публичное ───
    def parse(self, text: str) -> Frame:
        raw = text.strip()
        low = raw.lower()
        # сложные предложения: условие, причина, цель
        m = re.match(r"^\s*(?:а\s+)?(?:если|когда)\s+(.+?),\s*(?:то\s+)?(.+?)[.!?]*$", low)
        if m and not re.match(r"^\s*(?:а\s+)?когда\s+\w+\s*\?", low):
            f = self._simple(m.group(2), raw)
            f.sub["condition"] = self._simple(m.group(1), m.group(1))
            return f
        m = re.match(r"^\s*(?:а\s+)?(?:чтобы|что бы)\s+(.+?),\s*(.+?)[.!?]*$", low)
        if m:
            f = self._simple(m.group(2), raw)
            f.sub["purpose"] = self._simple(m.group(1), m.group(1))
            return f
        m = re.match(r"^(.+?),?\s+(?:потому что|так как|ведь)\s+(.+?)[.!?]*$", low)
        if m:
            f = self._simple(m.group(1), raw)
            f.sub["cause"] = self._simple(m.group(2), m.group(2))
            return f
        m = re.match(r"^\s*(?:а\s+)?что\s+(?:будет|случится|произойд[её]т|станет)(?:\s+(?:с|со)\s+([а-яё]+))?,?\s+(?:если|когда)\s+(.+?)\s*\??$", low)
        if m:
            f = Frame(act="question", wh="что", wh_role="result", pred="быть", tense="futr", raw=raw)
            f.sub["condition"] = self._simple(m.group(2), m.group(2))
            if m.group(1):
                f.subj = self._ref_for(m.group(1))
            f.words = self._tokens(low)
            return f
        return self._simple(low, raw)

    # ─── простое предложение ───
    def _tokens(self, low: str) -> List[str]:
        return WORD.findall(low)

    def _morphological_evidence(self, words: List[str]) -> List[Dict]:
        """Сохраняет альтернативы морфологического разбора, не выбирая смысл за контекст.

        Методы анализа фиксируются как названия классов: это отличает словарный
        разбор от эвристического без сохранения внутренних объектов pymorphy.
        """
        evidence = []
        if self.morph is None:
            return evidence
        for position, word in enumerate(words):
            if not word or not word[0].isalpha():
                continue
            candidates = []
            try:
                parses = self.morph.parse(word)[:5]
            except Exception:
                parses = []
            for parsed in parses:
                tag = getattr(parsed, "tag", None)
                stack = getattr(parsed, "methods_stack", ()) or ()
                path = []
                for step in stack:
                    analyzer = step[0] if isinstance(step, (tuple, list)) and step else step
                    path.append(type(analyzer).__name__)
                candidates.append({
                    "lemma": str(getattr(parsed, "normal_form", "") or ""),
                    "pos": str(getattr(tag, "POS", "") or ""),
                    "grammemes": sorted(str(x) for x in getattr(tag, "grammemes", ()) or ()),
                    "score": float(getattr(parsed, "score", 0.0) or 0.0),
                    "analysis_path": path,
                })
            evidence.append({
                "position": position,
                "surface": word,
                "candidates": candidates,
            })
        return evidence

    def _best(self, w: str, prefer=None, context_words=None, index=None, governing_prep=None):
        """Выбирает морфологический разбор с учётом локального согласования.

        Порядок pymorphy остаётся резервом: контекст влияет только при наличии
        грамматического свидетельства, а не через словарь конкретных слов.
        """
        ps = self.morph.parse(w)[:5]
        if not ps:
            return None

        # Сохраняем прежний приоритет явно запрошенной части речи.
        if prefer:
            preferred = [p for p in ps if p.tag.POS in prefer]
            if preferred:
                ps = preferred

        if context_words is None or index is None:
            return ps[0]

        def agreement(left, right):
            lp, rp = left.tag.POS, right.tag.POS
            if (lp in ("ADJF", "PRTF") and rp == "NOUN") or (rp in ("ADJF", "PRTF") and lp == "NOUN"):
                fields = ("case", "number", "gender")
            else:
                return False
            compared = 0
            for field in fields:
                lv, rv = getattr(left.tag, field, None), getattr(right.tag, field, None)
                if lv and rv:
                    compared += 1
                    if lv != rv:
                        return False
            return compared >= 1

        neighbors = []
        for neighbor_index in (index - 1, index + 1):
            if 0 <= neighbor_index < len(context_words):
                neighbor_word = context_words[neighbor_index]
                if neighbor_word and neighbor_word[0].isalpha():
                    try:
                        neighbors.append(self.morph.parse(neighbor_word)[:3])
                    except Exception:
                        pass

        scored = []
        for order, candidate in enumerate(ps):
            score = float(getattr(candidate, "score", 0.0) or 0.0)
            for alternatives in neighbors:
                if any(agreement(candidate, other) for other in alternatives):
                    score += 0.15
            # Предлог задаёт падежную рамку; используем уже имеющуюся
            # грамматическую модель управления, не перечень слов-исключений.
            prep_context = governing_prep
            if prep_context is None and index > 0:
                prep_context = context_words[index - 1]
            if prep_context:
                allowed_cases = {case for prep, case in PREP_ROLE if prep == prep_context}
                candidate_case = getattr(candidate.tag, "case", None)
                if candidate_case and candidate_case in allowed_cases:
                    score += 0.20
            scored.append((score, -order, candidate))
        return max(scored, key=lambda item: (item[0], item[1]))[2]

    def _simple(self, low: str, raw: str) -> Frame:
        f = Frame(raw=raw)
        toks = self._tokens(low)
        f.words = [t for t in toks if t[0].isalpha()]
        f.morphology = self._morphological_evidence(f.words)
        if "?" in toks or raw.strip().endswith("?"):
            f.act = "question"
        words = [t for t in toks if t not in (",", ".", "!", ";", ":")]
        names = {n.lower() for n in self.known_names()}
        # вопросительное слово и частица «ли»
        for i, w in enumerate(words):
            if w in WH and (i == 0 or words[i - 1] in ("а", "и", "ну", "так", ",") or f.act == "question"):
                if i <= 1 or f.act == "question":
                    f.wh = WH[w]
                    f.act = "question"
                    break
        if "ли" in words:
            f.wh = f.wh or "ли"
            f.act = "question"
        if f.act == "question" and not f.wh:
            f.wh = "ли"
        # повелительное наклонение
        for command_index, w in enumerate(words[:2]):
            p = self._best(w, ("VERB",), context_words=words, index=command_index)
            if p.tag.POS == "VERB" and "impr" in p.tag:
                f.act = "command" if f.act != "question" else f.act
        # разметка слов
        i, n = 0, len(words)
        consumed = set()
        prep = None
        cand_nom, cand_obj, cand_dat = [], [], []
        pending_mods: List[str] = []
        pending_mods_negated: List[bool] = []
        pending_modifier_negation = False
        nouns: List[Ref] = []
        pending_owner = None
        pending_spatial_relation = None
        dash = False
        for i, w in enumerate(words):
            if w in ("—", "–", "-"):
                dash = True
                f.copula = True
                continue
            if w in {"это", "этот", "эта", "эти", "этого", "этой", "этому", "этим", "этом",
                     "эту", "этих", "этими", "тот", "та", "то", "те", "того", "той", "тому",
                     "тем", "том", "ту", "тех", "теми", "такой", "такая", "такое",
                     "такие", "такого", "такому", "таким", "таком", "такую", "таких",
                     "такими"}:
                f.demonstratives.append((w, i))
                if i == 0 or (i > 0 and words[i - 1] in ("а", "и", "ну")):
                    f.deictic = True
            if w == "это" and i == 0:
                f.deictic = True
                continue
            if w == "это" and i > 0 and not f.pred:
                f.copula = True
                continue
            if w in ("бы", "б"):
                f.modal_particles.append(w)
                f.mood = "conditional"
                f.operators.append({
                    "kind": "conditional",
                    "token_index": i,
                    "target": f.pred or "",
                    "target_role": "matrix_predicate",
                    "scope": "predicate",
                })
                continue
            if w == "не":
                # «не пушистая кошка»: отрицание относится к определению,
                # а не ко всему предложению. «я не вижу пушистую кошку»
                # по-прежнему отрицает сказуемое.
                look = i + 1
                while look < len(words) and words[look] in DEGREE:
                    look += 1
                if look < len(words):
                    next_parse = self._best(words[look], context_words=words, index=look)
                    next_pos = str(next_parse.tag.POS or "") if next_parse else ""
                    previous = i - 1
                    while previous >= 0 and words[previous] in ("не", "бы", "б"):
                        previous -= 1
                    copular_predicate = (
                        previous >= 0
                        and self._best(words[previous], context_words=words, index=previous).normal_form == "быть"
                    )
                    if not copular_predicate and next_pos in ("ADJF", "PRTF") and self._next_noun(words, look, context_words=words) is not None:
                        pending_modifier_negation = True
                        f.negation_scopes.append({
                            "token_index": i, "target_index": look,
                            "target": words[look], "lemma": next_parse.normal_form,
                            "pos": next_pos, "scope": "nominal_modifier",
                        })
                        continue
                    if not copular_predicate and next_pos in ("ADJF", "ADJS", "PRTF", "PRTS") and nouns:
                        pending_modifier_negation = True
                        f.negation_scopes.append({
                            "token_index": i, "target_index": look,
                            "target": words[look], "lemma": next_parse.normal_form,
                            "pos": next_pos, "scope": "nominal_modifier",
                        })
                        continue
                    scope = (
                        "copular_complement" if copular_predicate and next_pos in ("ADJF", "ADJS", "PRTF", "PRTS")
                        else "infinitive_or_predicate" if next_pos in ("INFN", "VERB")
                        else "predicate_or_clause"
                    )
                    # Ближайший предшествующий предикат — непосредственный
                    # носитель вложенного действия: «не быть» внутри «не смогла».
                    parent_target = None
                    parent_token_index = None
                    for parent_index in range(i - 1, -1, -1):
                        parent_parse = self._best(
                            words[parent_index], context_words=words, index=parent_index
                        )
                        if parent_parse.tag.POS in ("VERB", "INFN"):
                            parent_target = parent_parse.normal_form
                            parent_token_index = parent_index
                            break
                    entry = {
                        "token_index": i, "target_index": look,
                        "target": words[look], "lemma": next_parse.normal_form if next_parse else words[look],
                        "pos": next_pos, "scope": scope, "scope_parent": parent_target,
                        "scope_parent_index": parent_token_index,
                    }
                    f.negation_scopes.append(entry)
                    f.operators.append({"kind": "negation", **entry})
                f.neg = True
                continue
            if w == "чем" and any(
                    token in {"больше", "меньше", "крупнее", "мельче", "выше", "ниже",
                              "длиннее", "короче", "тяжелее", "легче", "шире", "уже"}
                    for token in words[:i]):
                # «больше ..., чем сейчас» — часть сравнения, не вопросительное слово.
                continue
            if w in WH or w == "ли":
                if w in WH:
                    ref = Ref(kind="wh", lemma=WH[w], surface=w, case=self._wh_case(w))
                    self._place_wh(f, ref, prep)
                    prep = None
                continue
            if w in TIME_WORDS:
                f.time = f.time or w
                continue
            if w in DEGREE:
                f.degree.append(w)
                continue
            p = self._best(w, context_words=words, index=i, governing_prep=prep)
            pos = str(p.tag.POS) if p and p.tag.POS else ""
            if w == "рядом":
                pending_spatial_relation = "near" if i + 1 < len(words) and words[i + 1] in ("с", "со") else None
                continue
            if pos == "PREP" or w in ("из-за",):
                prep = "рядом_с" if pending_spatial_relation == "near" and w in ("с", "со") else w
                if prep == "рядом_с":
                    pending_spatial_relation = None
                continue
            if w in ("себя", "себе", "собой", "собою"):
                ref = Ref(kind="refl", lemma="себя", surface=w, case=self._pron_case(w) if w != "себе" else "datv")
                if prep:
                    self._add_pp(f, prep, ref)
                    prep = None
                else:
                    cand_obj.append((i, ref))
                continue
            if w in SPEAKER_POSS:
                pending_owner = "speaker"
                continue
            if w in SELF_POSS:
                pending_owner = "self"
                continue
            if w in SPEAKER_WORDS or w in SELF_WORDS or w in THIRD or w in ("мы", "нас", "нам", "вы", "вас", "вам"):
                kind = "speaker" if w in SPEAKER_WORDS or w in ("мы", "нас", "нам") else \
                       "self" if w in SELF_WORDS or w in ("вы", "вас", "вам") else "third"
                case = self._pron_case(w)
                ref = Ref(kind=kind, lemma=w, surface=w, case=case,
                          gender=THIRD.get(w, ""), number="plur" if THIRD.get(w) == "plur" or w in ("мы", "нас", "нам") else "sing")
                # Определения могут стоять и перед местоимением:
                # «умная я», «пушистый ты». Не теряем их при создании Ref.
                if pending_mods:
                    ref.mods = pending_mods
                    ref.mods_negated = pending_mods_negated
                    pending_mods, pending_mods_negated = [], []
                if pending_owner:
                    ref.owner = pending_owner
                    pending_owner = None
                if prep:
                    self._add_pp(f, prep, ref)
                    prep = None
                elif case == "nomn":
                    cand_nom.append((i, ref))
                elif case == "datv":
                    cand_dat.append((i, ref))
                else:
                    cand_obj.append((i, ref))
                continue
            # глагол / инфинитив / слово состояния / краткое прилагательное
            if pos == "VERB" or (pos == "INFN" and not f.pred):
                if p.normal_form == "есть" and pos == "VERB" or (w == "есть" and not f.pred):
                    f.pred = f.pred or "есть"   # «у меня есть кошка» / «кит есть рыба»
                    f.pred_pos = f.pred_pos or "VERB"
                    continue
                if not f.pred or f.pred in COPULA_VERBS:
                    if f.pred in COPULA_VERBS:
                        f.copula = True
                    f.pred, f.pred_pos, f.pred_word = p.normal_form, str(pos), w
                    f.tense = next((t for t in ("past", "pres", "futr") if t in p.tag), "")
                    f.person = next((t for t in ("1per", "2per", "3per") if t in p.tag), "")
                    if f.pred in COPULA_VERBS:
                        f.copula = True
                else:
                    f.xcomp = f.xcomp or p.normal_form
                continue
            if pos == "INFN":
                f.xcomp = (f.xcomp + " " + p.normal_form).strip() if f.xcomp else p.normal_form
                continue
            after_dat = i > 0 and words[i - 1] in ("мне", "тебе", "ему", "ей", "нам", "вам", "им")
            # Сравнительная степень — полноценное свойство объекта,
            # а не слово, которое можно отбросить при извлечении фактов.
            comparative = {
                "больше": "большой", "меньше": "маленький",
                "крупнее": "крупный", "мельче": "мелкий",
                "выше": "высокий", "ниже": "низкий",
                "длиннее": "длинный", "короче": "короткий",
                "тяжелее": "тяжёлый", "легче": "лёгкий",
                "шире": "широкий", "уже": "узкий",
                "быстрее": "быстрый", "медленнее": "медленный",
            }
            if w in comparative:
                prop = comparative[w]
                if nouns and not any(ref.case == "nomn" for ref in nouns) and not cand_nom:
                    # «кислорода было больше»: родительный участник задаёт
                    # измеряемую величину, а не теряется как дополнение.
                    ref = nouns[-1]
                    if ref.case == "gent":
                        cand_nom.append((ref.pos, ref))
                        nouns.remove(ref)
                if nouns:
                    f.nominal_properties.append((prop, pending_modifier_negation))
                    pending_modifier_negation = False
                    f.copula = True
                elif not f.nominal:
                    f.nominal = Ref(kind="thing", lemma=prop, surface=w)
                    f.copula = True
                continue
            if pos in ("PRED", "ADVB") and not prep and ("Prdx" in p.tag or pos == "PRED"
                                                         or self._state_adverb(p) or after_dat):
                if not f.pred:
                    f.pred, f.pred_pos, f.pred_word = p.normal_form, "STATE", w
                continue
            if after_dat and pos == "ADJS" and not f.pred:      # «мне тоскливо» — состояние, а не свойство
                f.pred, f.pred_pos, f.pred_word = w, "STATE", w
                continue
            if pos == "ADJS" or (pos == "PRTS"):
                if nouns and (not f.pred or f.pred in COPULA_VERBS):
                    # После существительного краткое прилагательное/причастие
                    # может быть ещё одним свойством: «кошка пушиста и ласкова».
                    f.nominal_properties.append((self._adj_lemma(p), pending_modifier_negation))
                    pending_modifier_negation = False
                    f.copula = True
                elif not f.pred or f.pred in COPULA_VERBS:
                    f.nominal = Ref(kind="thing", lemma=self._adj_lemma(p), surface=w)
                    f.copula = True
                    f.pred = f.pred if f.pred in COPULA_VERBS else ""
                continue
            if pos == "NUMR":
                # Числительное — количество, не качественное свойство объекта.
                continue
            if pos in ("ADJF", "PRTF", "ADJS"):
                # Прилагательное после инфинитива-связки — именная часть,
                # даже если дальше в предложении встречается другое существительное.
                previous = i - 1
                while previous >= 0 and words[previous] in ("не", "бы", "б"):
                    previous -= 1
                follows_copular_infinitive = (
                    previous >= 0
                    and self._best(words[previous], context_words=words, index=previous).normal_form == "быть"
                )
                if follows_copular_infinitive:
                    f.nominal = Ref(kind="thing", lemma=self._adj_lemma(p), surface=w)
                    f.copula = True
                    continue
                # Определение перед существительным либо свойство после него.
                nxt = self._next_noun(words, i, context_words=words)
                if nxt is not None and not (dash and not cand_nom):
                    pending_mods.append(self._adj_lemma(p))
                    pending_mods_negated.append(pending_modifier_negation)
                    pending_modifier_negation = False
                elif nouns and not f.pred:
                    f.nominal_properties.append((self._adj_lemma(p), pending_modifier_negation))
                    pending_modifier_negation = False
                    f.copula = True
                else:
                    f.nominal = f.nominal or Ref(kind="thing", lemma=self._adj_lemma(p), surface=w)
                    if not f.pred:
                        f.copula = True
                continue
            if pos == "NOUN" or (w in names) or w.capitalize() in self.known_names() or re.match(r"^[a-z]", w):
                ref = self._noun_ref(w, p, names)
                ref.mods = pending_mods
                ref.mods_negated = pending_mods_negated
                ref.owner = pending_owner
                pending_mods, pending_mods_negated, pending_owner = [], [], None
                if prep:
                    self._add_pp(f, prep, ref)
                    prep = None
                    continue
                if (dash or f.copula) and cand_nom and ref.case in ("nomn", "accs", "ablt", "") and not f.nominal:
                    f.nominal = ref
                    continue
                ref.pos = i
                nouns.append(ref)
                continue
        # роли по падежам и согласованию
        verb_pos = next((j for j, w in enumerate(words) if f.pred_word and w == f.pred_word), len(words))
        finite = f.pred_pos == "VERB" and f.pred not in ("есть",)
        pred_index = next((j for j, token in enumerate(words) if token == f.pred_word), None)
        pred_parse = self._best(f.pred_word, ("VERB",), context_words=words, index=pred_index) if finite and f.pred_word else None
        vt = pred_parse.tag if pred_parse else None
        def agrees(r):
            if not vt:
                return True
            if vt.number and r.number != vt.number:
                return False
            if "past" in vt and vt.number == "sing" and vt.gender and r.gender and r.gender != vt.gender:
                return False
            return True
        free = []
        for r in nouns:
            if r.case == "datv" and r.anim:
                cand_dat.append((r.pos, r))
            else:
                free.append(r)
        if not cand_nom and free and (finite or f.copula or not f.pred or f.pred_pos in ("STATE",)):
            subj = next((r for r in free if r.case == "nomn" and agrees(r) and r.pos < verb_pos), None) \
                or next((r for r in free if r.case == "nomn" and agrees(r)), None)
            if subj is not None:
                cand_nom.append((subj.pos, subj))
                free.remove(subj)
        for r in free:
            if (f.copula or (not f.pred and cand_nom)) and r.case == "nomn" and not f.nominal and cand_nom:
                f.nominal = r
            else:
                cand_obj.append((r.pos, r))
        if cand_nom:
            f.subj = cand_nom[0][1]
            if len(cand_nom) > 1 and not f.nominal and (f.copula or not f.pred or f.pred in COPULA_VERBS):
                f.nominal = cand_nom[1][1]
                f.copula = True
            elif len(cand_nom) > 1 and not f.obj:
                # «кошку видит собака» — второй именительный часто винительный неодушевлённого
                f.obj = cand_nom[1][1]
        if cand_dat:
            f.experiencer = cand_dat[0][1]
        if len(cand_obj) > 1:
            f.others = [r for _, r in cand_obj[1:]]
        if cand_obj:
            first = cand_obj[0][1]
            if not f.subj and first.case in ("accs", "gent") and not f.pred:
                f.subj = first
            else:
                f.obj = f.obj or first
        # «себя» — тот же, кто подлежащее; без подлежащего в просьбе/вопросе к Эхо — сама Эхо
        refl_kind = f.subj.kind if f.subj is not None and f.subj.kind in ("speaker", "self") else \
            ("speaker" if f.person == "1per" else "self")
        for r in [f.obj, f.experiencer] + list(f.adj.values()):
            if r is not None and r.kind == "refl":
                r.kind = refl_kind
        if f.subj is not None and f.subj.kind in ("speaker", "self") and not f.pred and f.obj is not None \
                and f.obj.kind == "person" and f.nominal is None:
            f.nominal, f.obj = f.obj, None
            f.copula = True
        if f.subj is None and f.wh in ("кто", "что") and f.wh_role == "subj":
            f.subj = Ref(kind="wh", lemma=f.wh, surface=f.wh)
        # «является ли кит рыбой», «был рыбой» — творительный при связке = именная часть
        if f.pred in COPULA_VERBS and f.obj is not None and f.obj.case == "ablt":
            f.nominal, f.obj = f.obj, None
            f.copula = True
        # «кит — млекопитающее» без глагола
        if not f.pred and f.nominal is not None:
            f.copula = True
        # «нравится» без подлежащего-лица: «мне нравятся собаки» — собаки = подлежащее, мне = экспериенцер
        # вопрос: на чьё место
        if f.wh and not f.wh_role:
            f.wh_role = {"где": "place", "когда": "time", "почему": "cause", "зачем": "purpose",
                         "как": "manner", "сколько": "count", "какой": "property", "ли": "truth",
                         "откуда": "source", "чей": "owner"}.get(f.wh)
        if f.wh == "какой":
            candidates = [r for r in nouns if r.lemma and r.kind in ("thing", "person")]
            if candidates:
                wh_positions = [j for j, token in enumerate(words)
                                if token in ("какой", "какая", "какое", "какие", "каков")]
                anchor = wh_positions[0] if wh_positions else 0
                f.wh_target = min(candidates, key=lambda ref: abs(ref.pos - anchor))
        if f.wh in ("кто", "что") and f.subj is not None and f.subj.kind != "wh" and f.wh_role == "subj":
            f.wh_role = "obj"
        return f

    # ─── помощники ───
    def _state_adverb(self, p) -> bool:
        return p.normal_form in ("холодно", "тепло", "жарко", "грустно", "весело", "скучно", "страшно", "больно",
                                 "хорошо", "плохо", "нормально", "одиноко", "интересно", "трудно", "легко",
                                 "тоскливо", "спокойно", "приятно", "неприятно", "стыдно", "обидно", "радостно")

    def _adj_lemma(self, p) -> str:
        nf = p.normal_form
        if p.tag.POS in ("ADJS", "PRTS"):
            for q in self.morph.parse(p.word):
                if q.tag.POS == "ADJF" and q.normal_form:
                    return q.normal_form
            full = self.morph.parse(nf)
            for q in full:
                if q.tag.POS in ("ADJF", "ADJS"):
                    return q.normal_form
        return nf

    def _next_noun(self, words, i, context_words=None) -> Optional[int]:
        context = context_words if context_words is not None else words
        for j in range(i + 1, min(i + 4, len(words))):
            q = self._best(words[j], context_words=context, index=j)
            if q.tag.POS == "NOUN" or words[j] in SPEAKER_WORDS | SELF_WORDS:
                return j
            if q.tag.POS not in ("ADJF", "PRTF", "ADVB", "CONJ") and words[j] not in DEGREE:
                return None
        return None

    def _noun_ref(self, w: str, p, names) -> Ref:
        latin = bool(re.match(r"^[a-z]", w))
        is_name = w in names or latin
        parses = [q for q in self.morph.parse(w)[:6] if q.tag.POS == "NOUN"] or [p]
        # Не теряем контекстный выбор _best(): раньше повторный разбор
        # без контекста мог снова подменить его первым вариантом pymorphy.
        noun = p if p is not None and p.tag.POS == "NOUN" else parses[0]
        # Если падеж не выражен, определяем роль по синтаксису и управлению.
        cases = {q.tag.case for q in parses if q.tag.case and q.normal_form == noun.normal_form}
        lemma = w if latin else noun.normal_form
        if w in names:
            lemma = w
        return Ref(kind="person" if is_name else "thing", lemma=lemma, surface=w,
                   number="plur" if noun.tag.number == "plur" else "sing", gender=noun.tag.gender or "",
                   case=noun.tag.case or "", anim=noun.tag.animacy == "anim", name=is_name, cases=cases)

    def _ref_for(self, w: str) -> Ref:
        p = self._best(w, ("NOUN",))
        return self._noun_ref(w, p, set())

    def _pron_case(self, w: str) -> str:
        if w in ("я", "ты", "он", "она", "оно", "они", "мы", "вы"):
            return "nomn"
        if w in ("мне", "тебе", "ему", "ей", "им", "нам", "вам", "нему", "ней"):
            return "datv"
        if w in ("мной", "тобой", "мною", "тобою", "ним", "ними"):
            return "ablt"
        if w in ("нём", "нем"):
            return "loct"
        return "accs"

    def _wh_case(self, w: str) -> str:
        return {"кто": "nomn", "что": "nomn", "кого": "accs", "кому": "datv", "кем": "ablt", "чего": "gent",
                "чем": "ablt", "чему": "datv"}.get(w, "")

    def _place_wh(self, f: Frame, ref: Ref, prep):
        if not ref.case and not prep:      # как, где, когда, почему, сколько — обстоятельства
            return
        if prep:
            role = PREP_ROLE.get((prep, ref.case)) or PREP_ROLE.get((prep, "loct")) or "about"
            f.adj[role] = ref
            f.wh_role = role
        elif ref.case == "nomn":
            f.wh_role = "subj"
        elif ref.case == "datv":
            f.wh_role = "experiencer"
        else:
            f.wh_role = "obj"
            f.obj = f.obj or ref

    def _add_pp(self, f: Frame, prep: str, ref: Ref):
        case = ref.case or ("loct" if prep in ("о", "об", "обо") else "")
        # «у» + родительный обычно выражает принадлежность («у кошки котёнок»),
        # но после уже заданного места может уточнять положение этого места:
        # «чашка на столе у окна» → стол NEAR окно.
        previous_location = next(
            (item[3] for item in reversed(f.adjuncts)
             if item[0] in {"place", "place2", "goal"}), None
        )
        role = "near" if prep in ("рядом_с", "около", "возле") or (
            prep == "у" and case == "gent" and previous_location is not None
        ) else PREP_ROLE.get((prep, case))
        if not role:
            for (pr, cs), r in PREP_ROLE.items():
                if pr == prep:
                    role = r
                    break
        role = role or "other"
        if prep == "при" and ref.lemma in ("помощь", "условие", "желание", "участие"):
            role = "instrument"      # «при помощи крыльев» — способ, а не причина
        # Сохраняем каждую группу отдельно. Если новая группа уточняет
        # предыдущую локацию, её опорой становится предыдущий объект:
        # «чашка на столе рядом с окном» → стол рядом с окном.
        location_roles = {"place", "place2", "goal"}
        anchor = None
        if role in location_roles:
            # Не всякая следующая группа места описывает предыдущий объект.
            # «на столе в комнате»: комната уточняет положение стола.
            # «в комнате на столе»: оба места относятся к чашке.
            previous = next(
                (item for item in reversed(f.adjuncts) if item[0] in location_roles), None
            )
            if previous is not None and previous[1] == "на" and prep == "в":
                anchor = previous[3]
        elif role == "near":
            anchor = next((item[3] for item in reversed(f.adjuncts) if item[0] in location_roles), None)
        f.adjuncts.append((role, prep, anchor, ref))
        # Старый словарь оставляем как совместимое представление,
        # но не позволяем одинаковым ролям затирать друг друга.
        key = role
        suffix = 2
        while key in f.adj:
            key = f"{role}{suffix}"
            suffix += 1
        f.adj[key] = ref


class Realizer:
    """Смысл → фраза. Лицо и согласование выводятся, а не берутся из заготовок."""

    def __init__(self, morph):
        self.morph = morph

    def inflect(self, word: str, *grams) -> str:
        if not word or " " in word:
            return word
        for p in self.morph.parse(word)[:3]:
            f = p.inflect(set(grams))
            if f:
                return f.word
        return word

    def noun(self, lemma: str, case: str = "nomn", plur: bool = False) -> str:
        if " " in lemma:
            head = lemma.split()
            return " ".join(self.inflect(w, case, "plur") if plur else self.inflect(w, case) for w in head)
        return self.inflect(lemma, case, "plur") if plur else self.inflect(lemma, case)

    def verb(self, lemma: str, person: str = "3per", number: str = "sing", tense: str = "pres",
             gender: str = "masc") -> str:
        parses = self.morph.parse(lemma)
        p = next((x for x in parses if x.tag.POS in ("INFN", "VERB")), parses[0])   # «мочь» — не существительное
        if tense == "past":
            grams = {"past", "plur"} if number == "plur" else {"past", gender or "masc"}
        else:
            grams = {"pres" if "impf" in p.tag else "futr", person, number}
        f = p.inflect(grams) or p.inflect({"pres", person, number}) or p.inflect({"futr", person, number})
        return f.word if f else lemma

    def adj(self, lemma: str, noun_lemma: str = "", case: str = "nomn", number: str = "sing",
            gender: str = "") -> str:
        if noun_lemma and not gender:
            t = self.morph.parse(noun_lemma)[0].tag
            gender = t.gender or "masc"
            number = "plur" if t.number == "plur" else number
        grams = {case, "plur"} if number == "plur" else {case, gender or "masc"}
        return self.inflect(lemma, *grams)

    def pronoun(self, who: str, case: str = "nomn") -> str:
        table = {"speaker": {"nomn": "ты", "gent": "тебя", "datv": "тебе", "accs": "тебя", "ablt": "тобой", "loct": "тебе"},
                 "self": {"nomn": "я", "gent": "меня", "datv": "мне", "accs": "меня", "ablt": "мной", "loct": "мне"}}
        return table[who][case]

    @staticmethod
    def cap(s: str) -> str:
        return s[:1].upper() + s[1:] if s else s

    @staticmethod
    def join(items: List[str]) -> str:
        items = [i for i in items if i]
        if len(items) <= 1:
            return "".join(items)
        return ", ".join(items[:-1]) + " и " + items[-1]
