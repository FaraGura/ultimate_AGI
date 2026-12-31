# echo_core/semantics.py
"""
Semantics — механика понимания: разбор → смысл → память → ответ.

  1. Лексикон в ПАМЯТИ, а не в коде: «нравиться» EXPRESSES LIKES, «устать» MEANS усталость.
     Его можно доучить фразой («Обожать — значит любить»), и всё остальное начнёт работать само.
  2. Разбор (frames.Parser) → утверждения (Prop): кто — отношение — что, с отрицанием и временем.
     Кто есть кто — с точки зрения Эхо: «я» говорящего = текущий собеседник, «ты» = сама Эхо.
  3. Утверждение само выбирает уровень памяти: о человеке — в его карточку, с временем — в эпизоды,
     состояние — в состояние человека, общее — в знания о мире, «чтобы…нужно» — в навыки.
  4. Вопрос = то же утверждение с дыркой. Один поиск по всем уровням памяти: факты (с наследованием),
     люди, эпизоды, навыки, собственное состояние, причины.
  5. Ответ строится из найденного утверждения грамматикой (Realizer): согласование, падежи, «я/ты/он».
  6. Реакции не вписаны вручную: настроение меняется по оценке смысла (насколько приятно и кого
     касается), а продолжение разговора выбирают общие правила — спросить о недостающем
     (причина неприятного состояния), ответить взаимностью (спросить то же самое у собеседника),
     помочь тем, что знаю (что помогает от этого состояния).
"""
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize
from speech.frames import Frame, Parser, Realizer, Ref

FLAG = "lexicon_v1"
# Что выражают слова — врождённый минимум; дальше учится.
LEXICON = {
    "LIKES": ["любить", "обожать"], "LIKES^": ["нравиться"],            # ^ — держатель в дательном («мне»)
    "NOT_LIKES": ["ненавидеть"], "HAS": ["иметь"], "CAN_DO": ["уметь", "мочь"],
    "LOCATED_IN": ["жить", "находиться", "обитать", "расти", "водиться"], "KNOWS": ["знать", "помнить"],
    "WANTS": ["хотеть", "желать", "мечтать"], "FEARS": ["бояться"], "NAME^": ["звать"],
    "DESCRIBE": ["рассказать", "рассказывать", "объяснить", "описать"],
}
STATE_NOUNS = ["дело", "настроение", "самочувствие", "жизнь", "состояние"]
SELF_PARTS = {"память": "memory", "знание": "knowledge", "настроение": "state", "дело": "state",
              "самочувствие": "state", "жизнь": "state", "состояние": "state", "характер": "state"}

REL_VERB = {"LIKES": "любить", "KNOWS": "знать", "WANTS": "хотеть", "FEARS": "бояться", "CAN_DO": "мочь",
            "LOCATED_IN": "находиться"}


@dataclass
class Prop:
    s: str                      # узел: «эхо», «собеседник сёма», «кошка»
    rel: str                    # LIKES, IS_A, HAS_PROPERTY, CAN_DO, HAS, STATE, EVENT, CAUSES, IDENTITY…
    o: str = ""
    neg: bool = False
    time: Optional[str] = None
    word: str = ""              # как это было сказано («устал», «грустно»)
    extra: Dict = field(default_factory=dict)


class Semantics:
    def __init__(self, core, u):
        self.core = core
        self.u = u
        self.db = core.db
        self.morph = core._get_morph_safe()
        self.parser = Parser(self.morph, self._names)
        self.r = Realizer(self.morph)
        self._seed()

    # ═════════════ Лексикон в памяти ═════════════
    def _seed(self):
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key=?", (FLAG,)):
            return
        self.core._current_user_text = "врождённое знание: значения слов"
        for rel, verbs in LEXICON.items():
            for v in verbs:
                self.core._learn_fact(v, "EXPRESSES", rel, method="innate", confidence=0.9)
        for n in STATE_NOUNS:
            self.core._learn_fact(n, "MEANS", "состояние", method="innate", confidence=0.9)
        self.core._last_statement = None
        self.db.execute("UPDATE learning_journal SET created=1, updated=1 WHERE method='innate' AND created>1 "
                        "AND relation IN ('EXPRESSES','MEANS')")
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, '1')", (FLAG,))

    def expresses(self, verb: str) -> Optional[str]:
        hits = self.u._out(verb, "EXPRESSES")
        if hits:
            return hits[0].upper()
        # выученная синонимия: «обожать — значит любить» (MEANS на глагол с известным значением)
        for m in self.u._out(verb, "MEANS"):
            h = self.u._out(m, "EXPRESSES")
            if h:
                return h[0].upper()
        return None

    def expressed_meanings(self, predicate: str) -> List[str]:
        """Return all meanings currently associated with a predicate.

        Keeping multiple senses visible prevents the first stored association
        from silently deciding what a polysemous word means in context.
        """
        meanings = []
        direct = self.u._out(predicate, "EXPRESSES")
        for item in direct:
            value = normalize(item.get("target", ""))
            if value and value not in meanings:
                meanings.append(value)
        for item in self.u._out(predicate, "MEANS"):
            concept = item.get("target", "")
            for expressed in self.u._out(concept, "EXPRESSES"):
                value = normalize(expressed.get("target", ""))
                if value and value not in meanings:
                    meanings.append(value)
        return meanings

    def semantic_profile(self, predicate: str) -> Dict:
        """Return all memory-grounded senses and their separate ontology paths."""
        direct = normalize(predicate)
        meanings = self.expressed_meanings(predicate)
        concepts = ([direct] if direct else []) + [
            value for value in meanings if value and value != direct
        ]
        classifications = {}
        ancestors = []
        paths = []
        try:
            for concept in concepts:
                branch = []
                for ancestor, path in self.u.ancestors(concept, depth=5):
                    key = normalize(ancestor)
                    if key and key not in branch:
                        branch.append(key)
                    if key and key not in ancestors:
                        ancestors.append(key)
                        paths.append(path)
                classifications[concept] = branch
        except Exception:
            pass
        return {
            "predicate": direct,
            "meaning": meanings[0] if len(meanings) == 1 else None,
            "meanings": meanings,
            "concepts": concepts,
            "ancestors": ancestors,
            "classifications": classifications,
            "ambiguous": len(meanings) > 1,
            "paths": paths,
        }

    def semantic_kind(self, predicate: str) -> Optional[str]:
        """Compatibility helper: return a class only when all known senses agree."""
        profile = self.semantic_profile(predicate)
        branches = list(profile["classifications"].values())
        if not branches:
            return None
        common = set(branches[0])
        for branch in branches[1:]:
            common.intersection_update(branch)
        if "cognitive_comprehension" in common:
            return "COGNITIVE_COMPREHENSION"
        return None

    def _names(self):
        p = self.u.persons
        return {x["name"] for x in p.all() if x.get("name")} if p else set()

    # ═════════════ Кто есть кто ═════════════
    @property
    def speaker(self) -> str:
        return self.u.user_node

    SELF = "эхо"

    def node(self, ref: Optional[Ref]) -> Optional[str]:
        if ref is None:
            return None
        if ref.kind == "speaker":
            return self.speaker
        if ref.kind == "self":
            return self.SELF
        if ref.kind == "third":
            return self.u.topic
        if ref.kind == "person":
            p = self.u.persons.find(ref.lemma) if self.u.persons else None
            return p or ref.lemma
        if ref.kind == "thing":
            if ref.lemma in (self.u.self_name, self.u.display_name.lower()):
                return self.SELF
            if self.u.persons and ref.surface and ref.surface.capitalize() in self._names():
                return self.u.persons.find(ref.surface)
            return normalize(ref.lemma)
        return None

    def is_person(self, node: Optional[str]) -> bool:
        return bool(node) and (node == self.SELF or node.startswith("собеседник"))

    def is_feeling(self, concept: str) -> bool:
        return self.u._is_feeling(concept)

    def concept_of(self, word: str) -> Optional[str]:
        c = self.u.means(word)
        if c:
            return c
        cw = self.core._canonical_concept(word)
        return cw if "чувство" in self.u._out(cw, "IS_A") else None

    # ═════════════ Разбор → утверждения ═════════════
    def operator_expression(self, f: Frame) -> Dict:
        """Return a dialogue-safe representation of predicate and operator scope.

        This is deliberately separate from confirmed-fact storage: a conditional
        or multiply-negated sentence must retain its structure without being
        flattened into the legacy Frame.neg boolean.
        """
        negations = [
            dict(item) for item in (getattr(f, "negation_scopes", []) or [])
            if isinstance(item, dict)
        ]
        nodes = {}
        for item in negations:
            target_index = item.get("target_index")
            if target_index is None:
                continue
            nodes[target_index] = {
                "operator": "NOT",
                "target": {
                    "index": target_index,
                    "surface": item.get("target", ""),
                    "lemma": item.get("lemma", ""),
                    "pos": item.get("pos", ""),
                },
                "scope": item.get("scope", "predicate_or_clause"),
                "children": [],
            }

        roots = []
        for item in negations:
            target_index = item.get("target_index")
            node = nodes.get(target_index)
            if node is None:
                continue
            parent_index = item.get("scope_parent_index")
            parent = nodes.get(parent_index)
            if parent is not None and parent is not node:
                parent["children"].append(node)
            else:
                node["governed_by"] = item.get("scope_parent")
                roots.append(node)

        modality = [
            {
                "kind": item.get("kind"),
                "target": item.get("target") or f.pred,
                "target_role": item.get("target_role"),
                "scope": item.get("scope", "predicate"),
                "token_index": item.get("token_index"),
            }
            for item in (getattr(f, "operators", []) or [])
            if item.get("kind") != "negation"
        ]
        # Составное сказуемое «матричный глагол + инфинитив» хранится
        # как отдельная область смысла. Не объявляем её модальностью:
        # без лексико-семантического анализа нельзя решить, это возможность,
        # желание, обязанность, начало действия или другой тип связи.
        if f.pred and f.xcomp:
            modality.append({
                "kind": "embedded_predicate",
                "target": f.xcomp,
                "target_role": "embedded_predicate",
                "governor": f.pred,
                "scope": "matrix_to_infinitive",
                "token_index": None,
            })
        matched_negations = set()

        def negates(lemma, parent=None, scopes=None):
            if not lemma:
                return False
            target = normalize(lemma)
            for item in negations:
                if normalize(item.get("lemma") or "") != target:
                    continue
                if normalize(item.get("scope_parent") or "") != normalize(parent or ""):
                    continue
                if scopes is not None and item.get("scope") not in scopes:
                    continue
                matched_negations.add(item.get("token_index"))
                return True
            return False

        # Собираем не просто плоский список отрицаний, а цепочку носителей:
        # матричный предикат -> вложенный инфинитив -> именная часть сказуемого.
        # Связь каждого оператора проверяется по его синтаксическому родителю.
        complement = None
        if f.nominal is not None and f.copula:
            complement = {
                "kind": "property_or_class",
                "value": f.nominal.lemma,
                "negated": negates(
                    f.nominal.lemma,
                    parent=f.xcomp or f.pred,
                    scopes={"copular_complement", "nominal_modifier"},
                ),
            }
        elif f.nominal is not None:
            complement = {
                "kind": "nominal",
                "value": f.nominal.lemma,
                "negated": negates(f.nominal.lemma, parent=f.xcomp or f.pred),
            }

        if f.xcomp:
            embedded = {
                "kind": "predicate",
                "predicate": f.xcomp,
                "negated": negates(
                    f.xcomp,
                    parent=f.pred or None,
                    scopes={"infinitive_or_predicate", "predicate_or_clause"},
                ),
            }
            if complement is not None:
                embedded["complement"] = complement
            complement = embedded

        expression = {
            "kind": "predicate",
            "predicate": f.pred or None,
            "negated": negates(
                f.pred,
                scopes={"infinitive_or_predicate", "predicate_or_clause"},
            ),
        }
        if complement is not None:
            expression["complement"] = complement
        if getattr(f, "mood", "indicative") == "conditional":
            expression = {"operator": "CONDITIONAL", "scope": expression}

        adjuncts = []
        for role, prep, anchor, target in (getattr(f, "adjuncts", []) or []):
            adjuncts.append({
                "role": role,
                "preposition": prep,
                "anchor": self.node(anchor) if anchor is not None and anchor.kind != "wh" else None,
                "target": self.node(target) if target is not None and target.kind != "wh" else None,
            })
        subclauses = {}
        for role, child in (getattr(f, "sub", {}) or {}).items():
            if child is None:
                continue
            try:
                subclauses[str(role)] = self.operator_expression(child)
            except Exception:
                subclauses[str(role)] = {"kind": "unavailable_clause"}

        return {
            "kind": "proposition",
            "subject": self.node(f.subj) if f.subj is not None and f.subj.kind != "wh" else None,
            "predicate": f.pred or None,
            "predicate_pos": f.pred_pos or None,
            "object": self.node(f.obj) if f.obj is not None and f.obj.kind != "wh" else None,
            "experiencer": self.node(f.experiencer) if f.experiencer is not None and f.experiencer.kind != "wh" else None,
            "complement": f.xcomp or None,
            "nominal_complement": f.nominal.lemma if f.nominal is not None else None,
            "nominal_properties": [
                {"property": prop, "negated": bool(negated)}
                for prop, negated in (getattr(f, "nominal_properties", []) or [])
            ],
            "adjuncts": adjuncts,
            "subclauses": subclauses,
            "mood": getattr(f, "mood", "indicative"),
            "modality": modality,
            "expression": expression,
            "operator_scope": roots,
            "scope_complete": (
                len(matched_negations) == len(negations)
                and all(item.get("token_index") in matched_negations for item in negations)
            ),
        }

    def props(self, f: Frame) -> List[Prop]:
        out: List[Prop] = []
        subj = self.node(f.subj) if f.subj is not None and f.subj.kind != "wh" else None
        neg = f.neg
        # Прилагательные внутри именной группы относятся к самому существительному:
        # «пушистая кошка спит», «я вижу пушистую кошку». Не теряем их,
        # даже если сказуемое описывает другое действие.
        if f.act == "statement":
            seen_modifiers = set()
            # Сказуемые прилагательные после существительного:
            # «кошка пушистая и ласковая». Это свойства одного носителя,
            # а не два взаимоисключающих значения единственного nominal.
            if subj:
                for modifier, modifier_negated in getattr(f, "nominal_properties", []) or []:
                    key = (subj, modifier, bool(modifier_negated))
                    if key not in seen_modifiers:
                        out.append(Prop(subj, "HAS_PROPERTY", modifier, neg=bool(modifier_negated)))
                        seen_modifiers.add(key)
            # Определения могут принадлежать не только главным ролям,
            # но и существительным внутри предложных групп: «на деревянном столе».
            refs = [f.subj, f.obj, f.nominal, f.experiencer]
            refs.extend((f.adj or {}).values())
            for _, _, anchor, target in (getattr(f, "adjuncts", []) or []):
                if anchor is not None:
                    refs.append(anchor)
                refs.append(target)
            refs.extend(f.others or [])
            seen_refs = set()
            for ref in refs:
                if ref is None or ref.kind == "wh" or not ref.lemma or id(ref) in seen_refs:
                    continue
                seen_refs.add(id(ref))
                holder = self.node(ref)
                if not holder:
                    continue
                modifiers = getattr(ref, "mods", []) or []
                modifier_negation = getattr(ref, "mods_negated", []) or []
                for index, modifier in enumerate(modifiers):
                    key = (holder, modifier, bool(modifier_negation[index]) if index < len(modifier_negation) else False)
                    if key not in seen_modifiers:
                        out.append(Prop(holder, "HAS_PROPERTY", modifier, neg=key[2]))
                        seen_modifiers.add(key)
        # Обрабатываем все пространственные группы, сохраняя их вложенность:
        # «чашка на столе рядом с окном»:
        # чашка LOCATED_IN стол; стол NEAR окно.
        adjuncts = getattr(f, "adjuncts", []) or []
        if adjuncts:
            for role, prep, anchor, target in adjuncts:
                if target is None or target.kind == "wh":
                    continue
                source = self.node(anchor) if anchor is not None else subj
                destination = self.node(target)
                if not source or not destination:
                    continue
                relation = (
                    "NEAR" if role == "near"
                    else "LOCATED_IN" if role in ("place", "place2", "goal")
                    else "HAS" if role == "with"
                    else None
                )
                if relation and not any(p.s == source and p.rel == relation and p.o == destination for p in out):
                    out.append(Prop(source, relation, destination, neg=neg, time=f.time))
        elif subj:
            # Совместимость со старыми Frame без списка adjuncts.
            place = f.adj.get("place") or f.adj.get("place2")
            if place is not None and place.kind != "wh":
                out.append(Prop(subj, "LOCATED_IN", place.lemma, neg=neg, time=f.time))
        if f.deictic and not f.pred and f.subj is not None and (f.subj.kind == "person" or (
                self.u.persons and f.subj.surface.capitalize() in self._names())) and f.nominal is None:
            return [Prop(self.speaker, "IDENTITY", f.subj.surface.capitalize(), neg=neg)]
        # именная часть: «кит — млекопитающее», «огонь горячий», «я Claude»
        if f.copula and f.nominal is not None:
            nom = f.nominal
            holder = subj or (self.speaker if (f.subj is None and nom.name) else None)
            # «X как Y» — сравнение, а не утверждение «X является Y».
            # Сохраняем отношение сходства отдельно, не записывая ложную
            # классификацию вроде «лев IS_A кошка».
            comparison = re.search(r"\bкак\s+([а-яё-]+)", (f.raw or "").lower())
            if comparison and holder:
                candidate = comparison.group(1)
                parsed = self.morph.parse(candidate)[:3] if self.morph else []
                noun = next((item for item in parsed if item.tag.POS == "NOUN"), None)
                if noun is not None:
                    out.append(Prop(holder, "SIMILAR_TO", noun.normal_form))
                    return out
            if nom.name or (self.u.persons and nom.surface.capitalize() in self._names()):
                if holder in (self.speaker,) or holder is None or (f.subj and f.subj.kind == "speaker"):
                    out.append(Prop(self.speaker, "IDENTITY", nom.surface.capitalize() if nom.surface else nom.lemma,
                                    neg=neg))
                    return out
            if holder:
                p_ = self._parse_lemma(nom.lemma)
                if p_ in ("ADJF", "ADJS", "PRTF", "PRTS"):
                    out.append(Prop(holder, "HAS_PROPERTY", nom.lemma, neg=neg))
                else:
                    tgt = " ".join(nom.mods + [nom.lemma]) if nom.mods else nom.lemma
                    out.append(Prop(holder, "IS_A", tgt, neg=neg))
                return out
        rel = self.expresses(f.pred) if f.pred else None
        if rel == "NAME^":
            who = self.node(f.obj) or (self.speaker if f.obj and f.obj.kind == "speaker" else None)
            cands = [r for r in ([f.subj, f.nominal] + list(f.others)) if r is not None and r.kind in ("thing", "person")]
            name = cands[0].surface if cands else ""
            if who and name:
                out.append(Prop(who, "NAME", name.capitalize()))
            return out
        if rel in ("LIKES", "LIKES^", "NOT_LIKES"):
            if rel == "LIKES^":
                holder, thing, plural = self.node(f.experiencer), f.subj, bool(f.subj and f.subj.number == "plur")
            else:
                holder, thing, plural = subj, f.obj, bool(f.obj and f.obj.number == "plur")
            obj = thing.lemma if thing is not None and thing.kind != "wh" else (f.xcomp or "")
            if thing is not None and thing.kind in ("speaker", "self", "person"):
                obj = self.node(thing) or obj
            r = "NOT_LIKES" if (rel == "NOT_LIKES") != neg else "LIKES"
            if holder:
                out.append(Prop(holder, r, obj, extra={"plural": plural}))
            return out
        if rel in ("HAS",) or (f.pred == "есть" and "owner" in f.adj):
            holder = self.node(f.adj.get("owner")) or subj
            thing = f.obj or (f.subj if f.adj.get("owner") else None)
            if holder and thing is not None:
                out.append(Prop(holder, "HAS", thing.lemma, neg=neg))
            return out
        if rel == "CAN_DO" and subj:
            what = " ".join(x for x in [f.xcomp, self._acc(f.obj)] if x)
            if what:
                out.append(Prop(subj, "CAN_DO", what, neg=neg))
            return out
        if rel == "LOCATED_IN" and subj:
            place = f.adj.get("place") or f.adj.get("place2") or f.adj.get("goal")
            if place is not None:
                if not any(p.s == subj and p.rel == "LOCATED_IN" and p.o == place.lemma for p in out):
                    out.append(Prop(subj, "LOCATED_IN", place.lemma, neg=neg))
            return out
        if rel in ("KNOWS", "WANTS", "FEARS") and subj:
            what = f.obj.lemma if f.obj is not None and f.obj.kind != "wh" else f.xcomp
            if what:
                out.append(Prop(subj, rel, what, neg=neg))
            return out
        # состояние: «мне грустно», «я устал», «мне холодно»
        if f.pred_pos == "STATE" and f.experiencer is not None:
            concept = self.concept_of(f.pred) or f.pred
            out.append(Prop(self.node(f.experiencer), "STATE", concept, neg=neg, time=f.time, word=f.pred_word))
            return out
        if f.pred_pos == "VERB" and subj:
            concept = self.concept_of(f.pred)
            if concept and self.is_feeling(concept):
                out.append(Prop(subj, "STATE", concept, neg=neg, time=f.time, word=f.pred_word,
                                extra={"context": f.adj.get("place") or f.adj.get("cause")}))
                return out
            # Настоящее время глагола выражает общую способность/привычку
            # («птицы летают», «пингвин не летает») и должно идти в тот же
            # путь знания, что и «умеет/может»: иначе вывод по категориям
            # («страус — это птица, значит летает») и отрицание теряются.
            cause = f.adj.get("cause")
            if cause is not None and cause.kind == "thing":
                out.append(Prop(cause.lemma, "CAUSES", self.u.event_key(f"{f.subj.lemma if f.subj else ''} {f.pred}")))
                return out
            if f.tense == "past" or (f.time and f.time not in ("всегда", "обычно", "часто", "иногда")):
                out.append(Prop(subj, "EVENT", f.pred, neg=neg, time=f.time,
                                extra={"frame": f, "object": f.obj.lemma if f.obj is not None and f.obj.kind == "thing" else None}))
                return out
            what = " ".join(x for x in [f.pred, self._acc(f.obj)] if x)
            out.append(Prop(subj, "CAN_DO", what, neg=neg))
        return out

    def _acc(self, ref: Optional[Ref]) -> str:
        if ref is None or ref.kind == "wh" or not ref.lemma:
            return ""
        return self.r.noun(ref.lemma, "accs", ref.number == "plur")

    def _parse_lemma(self, lemma: str) -> str:
        if not self.morph or " " in lemma:
            return "NOUN"
        return str(self.morph.parse(lemma)[0].tag.POS or "")

    # ═════════════ Утверждения → память ═════════════
    def learn(self, f: Frame, text: str) -> Optional[str]:
        props = self.props(f)
        if not props:
            return None
        # A place attached to a temporary state («устал на работе») is part
        # of that episode's context, not a standalone claim that the person
        # is located there. The STATE proposition keeps this context in its
        # extra fields and Understanding stores it with the reported state.
        state_contexts = {
            context.lemma
            for prop in props
            if prop.rel == "STATE"
            and (context := prop.extra.get("context")) is not None
            and getattr(context, "lemma", None)
        }
        if state_contexts:
            props = [
                prop for prop in props
                if not (prop.rel == "LOCATED_IN" and prop.o in state_contexts)
            ]
        said, handled = [], False
        for p in props:
            r = self._store(p, text)
            if r is not None:
                handled = True
                if r:
                    said.append(r)
        return " ".join(said) if handled else None

    def _store(self, p: Prop, text: str) -> Optional[str]:
        u = self.u
        if p.rel == "IDENTITY":
            return u.identity_claim(p.o, negated=p.neg)
        if p.rel == "NAME":
            if p.s == self.speaker:
                return u.identity_claim(p.o, negated=False, introduced=True)
            return None     # имя самой Эхо — через подтверждение в ядре
        if p.rel == "STATE":
            return u.state_of(p.s, p.o, p.word, neg=p.neg, context=p.extra.get("context"), text=text)
        if p.rel == "EVENT":
            ev = u.levels.parse_event(text) if u.levels else None
            if ev:
                return u.remember_event(ev)
            return None
        if p.rel == "CAUSES":
            u._learn(p.s, "CAUSES", p.o, text=text)
            self.core._last_statement = None
            u.affect.feel(+0.04, "я узнала новую причину")
            return f"Поняла причину: {u._say_cause(p.s, p.o)}."
        rel = ("NOT_" + p.rel) if p.neg and not p.rel.startswith("NOT_") else p.rel
        # Общие знания о мире (определения, признаки, умения, места) — зона ядра:
        # только оно пишет их с источником и доверием и подтверждает усвоение
        # репликой «[DUL] Я запомнила: …». Разобранное ядром утверждение поэтому
        # не дублируем у себя: иначе ядро увидит уже готовый факт, и подтверждение
        # усвоения подменится ответом «Я знаю, что …». Сама записываю лишь «голый»
        # признак («бритва острая»), который извлекатель ядра не разбирает.
        if not self.is_person(p.s) and p.rel in ("IS_A", "HAS_PROPERTY", "CAN_DO", "LOCATED_IN"):
            # Признак («бритва острая») ядро как отдельный факт не разбирает —
            # запоминаю и подтверждаю сама. Определения («X это Y»), умения
            # («X умеет делать») и места пишет и подтверждает ядро своей репликой.
            if p.rel == "HAS_PROPERTY" or p.extra.get("bare"):
                self.core._current_user_text = text
                fact = self.core._learn_fact(p.s, rel, p.o, method="statement")
                if fact:
                    self.core._note("learning")
                    return "Я запомнила: " + self.core._fact_to_text(fact) + "."
            return None
        # Остальные отношения идут единым путём записи с источником и доверием.
        fact = u._learn(p.s, rel, p.o, text=text)
        self.core._last_statement = None if self.is_person(p.s) else (dict(fact) if fact else None)
        if not fact:
            return None
        if p.s.startswith("собеседник") and p.rel in ("LIKES", "NOT_LIKES"):
            return u.on_stance(p.s, p.rel, p.o, p.extra.get("plural", False))
        # Запись знания не является речевой реакцией.
        # После сохранения передаю ход общему диалоговому слою: он должен
        # решить, как продолжить разговор, а не просто повторить пропозицию.
        return None

    # ═════════════ Вопрос → поиск → ответ ═════════════
    def answer(self, f: Frame, text: str) -> Optional[str]:
        """Единый поиск ответа. Каждая ветка — свой механизм; разум отмечает, каким
        механизмом построен ответ (это нужно, чтобы потом понимать свои действия)."""
        mind = getattr(self.core, "mind", None)
        mark = mind.mark() if mind else 0
        mech, result = self._answer(f, text)
        if result is not None and mind and mech and not mind.noted_since(mark):
            mind.note(mech)
        return result

    def _answer(self, f: Frame, text: str):
        u = self.u
        wh, role = f.wh, f.wh_role
        subj = self.node(f.subj) if f.subj is not None and f.subj.kind != "wh" else None
        rel = self.expresses(f.pred) if f.pred else None
        # «что будет, если …» / «почему …» — механизмы причин
        if role == "result":
            return "prediction", u._what_if(text)
        if wh == "почему":
            return "causal", u._why(text)
        # «Когда это произошло?» — ищем сохранённые экземпляры событий и
        # наблюдений. Время записи не подменяет время самого события.
        if wh == "когда" and f.subj is not None:
            clock = getattr(self.core, "time_sense", None)
            subject = self.node(f.subj) or getattr(f.subj, "lemma", "")
            if clock is not None and subject:
                occurrences = clock.recent_occurrences(
                    subject=subject,
                    action=f.pred if f.pred and f.pred not in ("быть", "есть") else None,
                    limit=12,
                )
                observations = clock.find_observations(subject=subject, limit=12)
                records = []
                for item in occurrences:
                    if item.get("occurred_at"):
                        records.append((item["occurred_at"], item.get("status", "reported"),
                                        item.get("source", ""), item.get("action", "")))
                for item in observations:
                    records.append((item["occurred_at"], item.get("status", "reported"),
                                    item.get("source", ""), item.get("predicate", "")))
                records.sort(key=lambda item: item[0], reverse=True)
                if records:
                    stamp, status, source, event = records[0]
                    try:
                        local_stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
                        shown = local_stamp.strftime("%d.%m.%Y в %H:%M")
                    except (TypeError, ValueError):
                        shown = stamp
                    certainty = "зафиксировано наблюдение" if status == "observed" else "сохранено сообщение"
                    return "temporal", f"Временная память: {certainty} о «{event or f.pred or subject}» — {shown}. Источник: {source or 'не указан'}."
                return "temporal", f"У меня пока нет сохранённого времени события, связанного с «{subject}»."
        # «Какая кошка?», «Какие свойства у металла?» — запрос свойств
        # конкретного понятия. Берём только действующие факты из Awareness,
        # чтобы не возвращать отвергнутые или неподтверждённые записи.
        if role == "property" and subj and (not f.pred or f.pred in ("быть", "являться", "становиться", "стать")):
            # «Какой чай?» — вопрос относится к ближайшему предмету,
            # а не автоматически к грамматическому подлежащему («я» в
            # конструкции «какой чай я выбрал?»).
            target_ref = getattr(f, "wh_target", None) or f.subj
            target_node = self.node(target_ref) if target_ref is not None else None
            subj = target_node or subj
            # «Какие свойства у металла?» — носитель свойств задаётся оборотом «у металла».
            owner = f.adj.get("owner")
            if subj in ("свойство", "качество", "характеристика") and owner is not None:
                subj = self.node(owner) or subj
            known = u.aw._out(subj, "HAS_PROPERTY")
            rejected = u.aw._out(subj, "NOT_HAS_PROPERTY")
            properties = list(dict.fromkeys(f.get("target", "") for f in known if f.get("target")))
            negatives = list(dict.fromkeys(f.get("target", "") for f in rejected if f.get("target")))
            if not properties and not negatives:
                return "property", f"Пока не знаю, какими свойствами обладает {self.subject_word(subj, 'gent')}."
            parts = []
            if properties:
                parts.append(self.say(Prop(subj, "HAS_PROPERTY", extra={"list": properties})))
            if negatives:
                parts.append(self.say(Prop(subj, "NOT_HAS_PROPERTY", extra={"list": negatives})))
            return "property", self.r.cap("; ".join(parts)) + "."
        # «как …»: навык (как + инфинитив) или состояние («как дела», «как ты», «как настроение»)
        if wh == "как":
            if f.pred_pos == "INFN" or (f.xcomp and not f.subj):
                return "procedure", u._procedure(text)
            if f.subj is not None and f.subj.owner == "self" and SELF_PARTS.get(f.subj.lemma) == "memory":
                return "describe", self.describe(f.subj.lemma)
            owner = self.node(f.adj.get("owner")) or (subj if subj in (self.SELF, self.speaker) else None) \
                or ({"self": self.SELF, "speaker": self.speaker}.get(f.subj.owner) if f.subj is not None else None)
            is_state = f.subj is not None and f.subj.kind == "thing" and u.means(f.subj.lemma) == "состояние"
            if is_state or (subj in (self.SELF, self.speaker) and not f.pred):
                return "self_state", self.state_answer(owner or self.SELF)
            return None, None
        if wh == "сколько" and subj == self.SELF and rel == "KNOWS":
            if f.obj is not None and f.obj.lemma in ("человек", "люди", "собеседник"):
                return "people", u.people_answer()
            return None, None    # «сколько ты знаешь» — метапамять ядра
        # «Кто я?», «Кто ты?», «Что такое кит?», «Кто такой Сёма?» — описать узел
        if wh in ("кто", "что") and not f.pred and subj:
            return "describe", self.describe(subj)
        if wh in ("кто", "что") and f.pred in ("такой", "такая", "такое") and subj:
            return "describe", self.describe(subj)
        # «Расскажи о себе / о кошке», «Что ты знаешь обо мне / о кошке?»
        about = f.adj.get("about")
        if about is not None and (rel in ("KNOWS", "DESCRIBE") or f.act == "command"):
            return self._describe_or_plan(self.node(about), rel == "DESCRIBE" or f.act == "command")
        if rel == "DESCRIBE" and f.obj is not None:
            return self._describe_or_plan(self.node(f.obj), True)
        if rel == "DESCRIBE" and f.subj is not None and f.subj.kind == "thing":
            return self._describe_or_plan(self.node(f.subj), True)
        # «Кого ты знаешь?» — люди
        if wh == "кто" and subj == self.SELF and rel == "KNOWS":
            return "people", u.people_answer()
        # да/нет и «что/кто» по отношениям
        if rel in ("LIKES", "LIKES^", "NOT_LIKES", "HAS", "WANTS", "FEARS") or (f.pred == "есть" and "owner" in f.adj):
            return "relation", self.relation_answer(f, rel)
        if wh == "ли" and f.pred_pos == "VERB" and subj in (self.SELF,):
            concept = self.concept_of(f.pred)
            if concept and self.is_feeling(concept):
                return "feeling", u._do_i_feel(concept)
        # события: «кто разбил чашку», «что случилось с чашкой», «что было вчера»
        if f.tense == "past" and wh in ("кто", "что"):
            return "episode", u._episode_query(text)
        return None, None

    def _describe_or_plan(self, node: Optional[str], explain: bool):
        """«Расскажи / объясни про X»: о себе и людях — описание; о вещах мира — решение
        разума: сказать всё сразу или вести по плану на несколько сообщений."""
        r = self.describe(node)
        if r is not None:
            return "describe", r
        mind = getattr(self.core, "mind", None)
        if explain and node and mind is not None:
            return "plan", mind.planner.explain(node)
        return None, None

    def relation_answer(self, f: Frame, rel: str) -> Optional[str]:
        u = self.u
        if rel == "LIKES^":
            holder = self.node(f.experiencer)
            thing = f.subj if f.subj is not None and f.subj.kind != "wh" else None
            plural = bool(thing and thing.number == "plur")
        elif rel == "HAS" or f.pred == "есть":
            holder = self.node(f.adj.get("owner")) or self.node(f.subj)
            thing = f.obj if f.obj is not None and f.obj.kind != "wh" else (f.subj if f.adj.get("owner") else None)
            plural = False
            rel = "HAS"
        else:
            holder = self.node(f.subj) if f.subj is not None and f.subj.kind != "wh" else None
            thing = f.obj if f.obj is not None and f.obj.kind != "wh" else None
            plural = bool(thing and thing.number == "plur")
        base = "LIKES" if rel in ("LIKES", "LIKES^") else rel
        if holder is None:
            return None
        if thing is None:          # «Что ты любишь?», «Что любит Сёма?»
            items = u._out(holder, base)
            negs = u._out(holder, "NOT_" + base)
            if holder == self.SELF and base == "LIKES" and not items:
                return "Я ещё не разобралась, что мне нравится. Спроси про что-то конкретное — я подумаю."
            if not items and not negs:
                return f"Не знаю. {self.r.cap(self.subject_word(holder))} мне про это не {'говорил' if holder != self.SELF else 'думала'}."
            parts = []
            if items:
                parts.append(self.say(Prop(holder, base, "", extra={"list": items})))
            if negs:
                parts.append(self.say(Prop(holder, "NOT_" + base, "", extra={"list": negs})))
            return self.r.cap("; ".join(parts)) + "."
        obj = self.node(thing) if thing.kind != "thing" else thing.lemma
        if holder == self.SELF and base == "LIKES":
            ans = u._self_attitude_answer(obj, plural)
            return ans + u.reciprocity(base, obj, plural)
        has = obj in u._out(holder, base)
        hasnot = obj in u._out(holder, "NOT_" + base)
        if not (has or hasnot):
            return f"Не знаю — {self.subject_word(holder)} мне этого не {'говорил' if holder != self.SELF else 'говорили'}."
        return ("Да, " if has else "Нет, ") + self.say(Prop(holder, base if has else "NOT_" + base, obj,
                                                             extra={"plural": plural})) + "."

    # ═════════════ Описание узла (кто/что это) ═════════════
    def describe(self, node: Optional[str]) -> Optional[str]:
        u = self.u
        if not node:
            return None
        if node == self.SELF:
            return u._about_self("расскажи о себе")
        if node.startswith("собеседник") and u.persons and u.persons.info(node):
            return u._person_profile(node)
        part = SELF_PARTS.get(node)
        if part == "memory" and u.levels:
            return u.levels.describe()
        return None     # о понятиях мира отвечает ядро (факты с наследованием)

    def state_answer(self, owner: str) -> str:
        if owner == self.SELF:
            return self.u._how_am_i()
        st = self.u._user_state()
        if st:
            return f"Ты говорил, что тебе было: {st['concept']} ({self.u.aw._when(st['ts'])}). Как сейчас?"
        return "Не знаю — расскажи, как ты?"

    # ═════════════ Утверждение → фраза ═════════════
    def subject_word(self, node: str, case: str = "nomn") -> str:
        if node == self.SELF:
            return self.r.pronoun("self", case)
        if node == self.speaker:
            return self.r.pronoun("speaker", case)
        if node.startswith("собеседник") and self.u.persons:
            name = self.u.persons.name_of(node) or "собеседник"
            return self.r.cap(self.r.inflect(name.lower(), case)) if case != "nomn" else name
        return self.r.noun(node, case)

    def _person_of(self, node: str) -> Tuple[str, str]:
        if node == self.SELF:
            return "1per", "sing"
        if node == self.speaker:
            return "2per", "sing"
        return "3per", "sing"

    def say(self, p: Prop) -> str:
        """Утверждение → фраза с правильным лицом. Никаких заготовок под ситуацию."""
        r, u = self.r, self.u
        prefixed_neg = p.rel.startswith("NOT_")
        neg = p.neg or prefixed_neg
        base = p.rel[4:] if prefixed_neg else p.rel
        who = self.subject_word(p.s)
        person, number = self._person_of(p.s)
        items = p.extra.get("list") or ([p.o] if p.o else [])
        if base == "LIKES":
            objs = r.join([u._liked_form(x) if not self.is_person(x) else self.subject_word(x, "accs") for x in items])
            also = "тоже " if p.extra.get("also") else ""
            return f"{who} {also}{'не ' if neg else ''}{r.verb('любить', person, number)} {objs}"
        if base == "HAS":
            holder = self.subject_word(p.s, "gent")
            prep = "у " + ("н" + holder if holder in ("его", "её", "их") else holder)
            return f"{prep} {'нет' if neg else 'есть'} {r.join(items)}"
        if base == "CAN_DO":
            return f"{who} {'не ' if neg else ''}{r.verb('мочь', person, number)} {r.join(items)}"
        if base == "PROCESS":
            # Настоящее действие/процесс: «пингвин летает», «пингвин не летает».
            # Отношение хранит глагол-сказуемое в o, а объект — в extra["object"].
            obj = p.extra.get("object") or ""
            tail = f" {r.noun(obj, 'accs')}" if obj else ""
            return f"{who} {'не ' if neg else ''}{r.verb(p.o, person, number)}{tail}"
        if base == "IS_A":
            return f"{who} — {'не ' if neg else ''}{r.join(items)}"
        if base == "HAS_PROPERTY":
            return f"{who} — {'не ' if neg else ''}{r.join([r.adj(x, p.s if not self.is_person(p.s) else '') for x in items])}"
        if base == "LOCATED_IN":
            return f"{who} {'не ' if neg else ''}{r.verb('находиться', person, number)} в {r.join([r.noun(x, 'loct') for x in items])}"
        if base in ("KNOWS", "WANTS", "FEARS"):
            v = {"KNOWS": "знать", "WANTS": "хотеть", "FEARS": "бояться"}[base]
            case = "gent" if base == "FEARS" else "accs"
            return f"{who} {'не ' if neg else ''}{r.verb(v, person, number)} {r.join([r.noun(x, case) for x in items])}"
        return u.core._fact_to_text({"source": p.s, "relation": p.rel, "target": p.o})
