import re, traceback
from typing import Optional, Dict, Any, List

class KnowledgeExtractor:
    PATTERNS = [
        ("definition", "IS_A", [
            r"\*{0,2}([A-ZА-ЯЁ][^:]+?)\*{0,2}:\s*(.+?)(?:\.|$)",
            r"\b(.+?)\s*[—–-]\s*это\s+(.+)",
            r"\b(.+?)\s*[—–-]\s+(?!это\b)(.+)", r"\b(.+?)\s+это\s+(.+)",
            r"\b(.+?)\s+является\s+(.+)",
        ]),
        ("meaning", "MEANS", [r"\b(.+?)\s+означает\s+(.+)"]),
        ("cause", "CAUSES", [r"\b(.+?)\s+вызывает\s+(.+)", r"\b(.+?)\s+приводит к\s+(.+)", r"\bесли\s+(.+?)\s*,\s*то\s+(.+)"]),
        ("property", "HAS_PROPERTY", [r"\b(.+?)\s+имеет\s+(.+)", r"\b(.+?)\s+обладает\s+(.+)"]),
        ("location", "LOCATED_IN", [r"\b(.+?)\s+находится в\s+(.+)", r"\b(.+?)\s+находится на\s+(.+)", r"\b(.+?)\s+лежит на\s+(.+)", r"\b(.+?)\s+лежит в\s+(.+)"]),
        ("action", "CAN_DO", [r"\b(.+?)\s+может\s+(.+)", r"\b(.+?)\s+умеет\s+(.+)", r"\b(.+?)\s+способен\s+(.+)"]),
    ]
    ADJ_PROPERTY_PATTERN = re.compile(r"\b(\w+)\s+(\w+(?:ый|ий|ой|ая|яя|ое|ее|ые|ие))\b", re.IGNORECASE)
    ADJ_ENDINGS = {"ый", "ий", "ой", "ая", "яя", "ое", "ее", "ые", "ие"}
    FALSE_ADJECTIVES = {"понятие", "здание", "собрание", "решение", "мнение", "среднее", "существо", "животное", "насекомое", "растение"}
    SUBJECT_STOP_WORDS = {
        "часто", "иногда", "или", "и", "но", "не", "очень", "весьма", "быстро", "всегда", "редко", "тоже", "также",
        "привет", "привет!", "здравствуйте", "здравствуйте!", "здравствуй", "здравствуй!", "добрый день", "доброе утро",
        "добрый вечер", "хай", "салют", "приветствую", "с удовольствием", "пожалуйста",
        "я", "мы", "ты", "вы", "он", "она", "оно", "они", "меня", "тебя", "его", "её", "нас", "вас", "их",
        "мне", "тебе", "ему", "ей", "нам", "вам", "им", "мной", "тобой", "ними", "нами", "вами",
        "на", "по", "за", "с", "в", "к", "у", "о", "от", "до", "из",
    }

    def __init__(self, causal_graph, db):
        self.causal_graph = causal_graph; self.db = db
        self.logger = getattr(causal_graph, 'logger', None)
        self._bridge_callback = None

    def _is_adjective(self, word: str) -> bool:
        w = word.lower().strip(".,!?():;\"'-")
        if w in self.FALSE_ADJECTIVES: return False
        for ending in self.ADJ_ENDINGS:
            if w.endswith(ending): return True
        return False

    def _preprocess_text(self, text: str) -> str:
        # Markdown is normalized line by line so emphasis cannot cross list boundaries.
        lines = []
        for line in text.splitlines():
            line = re.sub(r"\*\*(.*?)\*\*", r"\1", line)
            line = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", line)
            line = re.sub(r"__(.*?)__", r"\1", line)
            line = re.sub(r"(?<!_)_([^_]+)_(?!_)", r"\1", line)
            lines.append(line)
        return "\n".join(lines)

    def _clean_response(self, text: str) -> str:
        lines = text.split('\n')
        cleaned = []
        for line in lines:
            stripped = line.strip()
            if re.match(r'^(Analyze|Here\'s a thinking|Note:|Thinking)', stripped, re.IGNORECASE): continue
            # Keep Markdown separators: the structural parser uses them as boundaries.
            cleaned.append(line)
        return '\n'.join(cleaned)

    def extract(self, text: str) -> Optional[Dict[str, Any]]:
        facts = self.extract_all(text)
        return facts[0] if facts else None

    def _strip_leading_preposition(self, text: str) -> str:
        morph = self._get_morph()
        if not morph:
            return text
        parts = text.split(maxsplit=1)
        if len(parts) == 2 and "PREP" in morph.parse(parts[0])[0].tag:
            return parts[1]
        return text

    def _classify_list_item(self, content: str) -> tuple[str, str]:
        text = content.strip().rstrip(".,!?;:")
        if not text:
            return "", ""

        morph = self._get_morph()
        if not morph:
            # Do not invent a relation when the required morphology engine fails.
            return "", ""

        negative = bool(re.match(r"^не\s+", text, re.IGNORECASE))
        positive_text = re.sub(r"^не\s+", "", text, count=1, flags=re.IGNORECASE) if negative else text
        first_word = re.match(r"[А-Яа-яЁё-]+", positive_text)
        if not first_word:
            return "", ""

        parses = morph.parse(first_word.group(0))
        if not parses:
            return "", ""
        best = parses[0]
        lemma = best.normal_form
        remainder = positive_text[first_word.end():].strip()

        # These predicates express possession, composition or classification,
        # not an action the subject is capable of performing.
        property_predicates = {
            "иметь", "обладать", "состоять", "являться",
            "характеризоваться", "содержать",
        }
        function_predicates = {
            "служить", "использоваться", "предназначаться", "предназначить",
        }
        location_predicates = {"находиться", "лежать", "располагаться"}
        cause_predicates = {"вызывать", "приводить"}
        capability_predicates = {"мочь", "уметь", "способный", "можно"}

        if lemma in capability_predicates:
            relation = "CAN_DO"
            object_text = remainder if negative and lemma in {"мочь", "уметь"} else positive_text
        elif lemma in property_predicates:
            relation = "IS_A" if lemma == "являться" else "HAS_PROPERTY"
            object_text = remainder or positive_text
        elif lemma in function_predicates:
            relation, object_text = "CAN_DO", positive_text
        elif lemma in location_predicates:
            relation, object_text = "LOCATED_IN", self._strip_leading_preposition(remainder or positive_text)
        elif lemma in cause_predicates:
            relation, object_text = "CAUSES", self._strip_leading_preposition(remainder or positive_text)
        else:
            grammemes = best.tag.grammemes
            if {"ADJF", "ADJS", "PRTF", "PRTS"} & grammemes:
                relation, object_text = "HAS_PROPERTY", positive_text
            elif "NOUN" in grammemes:
                relation, object_text = "IS_A", positive_text
            elif {"VERB", "INFN"} & grammemes:
                relation, object_text = "CAN_DO", positive_text
            else:
                return "", ""

        if negative:
            relation = {
                "IS_A": "NOT_IS_A",
                "HAS_PROPERTY": "NOT_HAS_PROPERTY",
                "CAN_DO": "NOT_CAN_DO",
                "LOCATED_IN": "NOT_LOCATED_IN",
                "CAUSES": "NOT_CAUSES",
            }.get(relation, "")
        return relation, object_text

    def _is_concept_subject(self, subject: str) -> bool:
        words = self._words(subject)
        if not words:
            return False
        morph = self._get_morph()
        if not morph:
            return True

        parses = morph.parse(words[-1])
        if not parses:
            return True
        if any("NOUN" in parse.tag for parse in parses):
            return True
        # Unknown names may be valid concepts; reject only words that morphology
        # confidently identifies as non-nominal grammatical forms.
        return all("UNKN" in parse.tag for parse in parses)

    def _first_sentence(self, text: str) -> str:
        """Keep a definition's object inside its first sentence."""
        abbreviations = {
            "г", "ул", "пер", "пр", "стр", "рис", "табл", "им",
            "т.д", "т.п", "т.е", "и.д", "и.п",
        }
        boundary = re.compile(r'(?<=[.!?])[\\"\'»”)]*\\s+(?=[А-ЯЁA-Z])')
        for match in boundary.finditer(text):
            prefix = text[:match.start()].rstrip()
            token_match = re.search(r'([^\\s]+)        """Extract one explicit definition without crossing a Markdown line."""
        candidate = re.sub(r"^#{1,6}\s*", "", line.strip()).strip()
        if not candidate or re.match(r"^(?:[*+-]|\d+[.)])\s+", candidate):
            return None

        section_labels = {
            "свойства", "свойство", "функции", "действия", "характеристики",
            "особенности", "дополнительно", "описание", "примечание",
            "определение", "применение", "использование", "пример", "примеры",
        }
        for knowledge_type, relation, patterns in self.PATTERNS:
            for pattern in patterns:
                match = re.fullmatch(pattern, candidate, re.IGNORECASE)
                if not match:
                    continue
                subject = match.group(1).strip().strip("*_ ").rstrip(".,!?;:")
                obj = self._first_sentence(match.group(2).strip()).strip().strip("*_ ").rstrip(".,!?;:")
                if (
                    len(subject) <= 1 or len(obj) <= 1
                    or subject.lower() in self.SUBJECT_STOP_WORDS
                    or subject.lower() in section_labels
                    or re.match(r"^не\s", obj, re.IGNORECASE)
                    or not self._is_concept_subject(subject)
                ):
                    continue
                if relation == "IS_A":
                    explicit_copula = bool(re.search(r"\bэто\b", candidate, re.IGNORECASE))
                    obj = re.sub(r"^это\s+", "", obj, count=1, flags=re.IGNORECASE)
                    if not explicit_copula:
                        inferred_relation, inferred_object = self._classify_list_item(obj)
                        if inferred_relation not in {"IS_A", "HAS_PROPERTY", "CAN_DO", "CAUSES", "LOCATED_IN"}:
                            continue
                        relation = inferred_relation
                        obj = inferred_object
                return {
                    "subject": subject,
                    "relation": relation,
                    "object": obj,
                    "type": knowledge_type,
                }
        return None

    def extract_all(self, text: str) -> List[Dict[str, Any]]:
        if not text or not text.strip():
            return []
        text = self._clean_response(self._preprocess_text(text.strip()))
        lines = text.splitlines()

        facts: List[Dict[str, Any]] = []
        current_subject = None
        current_heading_level = None
        list_section = True
        last_list_indent = -1
        last_list_item_is_section = True
        accepted_sections = {
            "свойства", "свойство", "функции", "действия",
            "характеристики", "особенности", "что умеет", "что может",
        }
        known_sections = accepted_sections | {
            "дополнительно", "описание", "примечание", "определение",
            "применение", "использование", "пример", "примеры",
        }

        # Stream through the document: each explicit definition starts a new
        # concept block; following list items belong to that concept until a
        # new section or ordinary prose closes the list.
        fence_char = None
        fence_length = 0
        for line in lines:
            indent = len(line) - len(line.lstrip(" \t"))
            stripped = line.strip()
            fence = re.match(r"^(`{3,}|~{3,})", stripped)
            if fence_char is not None:
                if fence and fence.group(1)[0] == fence_char and len(fence.group(1)) >= fence_length:
                    fence_char = None
                    fence_length = 0
                continue
            if fence:
                fence_char = fence.group(1)[0]
                fence_length = len(fence.group(1))
                continue
            if not stripped:
                continue

            # Negation is evaluated per statement, never as a document-wide
            # short-circuit that could discard facts on neighboring lines.
            statement = re.sub(r"^(?:[*+-]|\d+[.)])\s+", "", stripped)
            heading_prefix = re.match(r"^(#{1,6})\s*(.*)$", statement)
            if heading_prefix:
                statement = heading_prefix.group(2)
            negative = self._extract_negation(statement)
            if negative:
                facts.append(negative)
                current_subject = negative["subject"]
                current_heading_level = len(heading_prefix.group(1)) if heading_prefix else None
                list_section = True
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            definition = self._definition_from_line(stripped)
            if definition:
                current_subject = definition["subject"]
                current_heading_level = len(heading_prefix.group(1)) if heading_prefix else None
                facts.append({**definition, "confidence": 0.6})
                list_section = True
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            if re.match(r"^(?:\*{3,}|_{3,}|-{3,})$", stripped):
                list_section = False
                continue

            heading = re.match(r"^(#{1,6})\s*(.+?)\s*#*$", stripped)
            section_text = heading.group(2).strip() if heading else stripped
            section_text = section_text.strip("*_ ").rstrip(":").strip().lower()
            is_label = section_text in known_sections or (
                stripped.endswith(":")
                and not re.match(r"^(?:[*+-]|\d+[.)])\s+", stripped)
            )
            if heading:
                heading_level = len(heading.group(1))
                starts_concept = (
                    current_subject is None
                    or (
                        current_heading_level is not None
                        and heading_level <= current_heading_level
                    )
                )
                if (
                    starts_concept
                    and section_text not in known_sections
                    and self._is_concept_subject(section_text)
                ):
                    current_subject = section_text
                    current_heading_level = heading_level
                    list_section = True
                    last_list_indent = -1
                    last_list_item_is_section = True
                else:
                    list_section = section_text in accepted_sections
                    last_list_indent = -1
                    last_list_item_is_section = True
                continue
            if is_label:
                list_section = section_text in accepted_sections
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            if not current_subject or not list_section:
                continue

            # Only explicit Markdown list items are facts. Free prose is not
            # silently converted into a property of the current concept.
            item_match = re.match(r"^(?:[*+-]|\d+[.)])\s+(.+)$", stripped)
            if not item_match:
                list_section = False
                continue

            content = item_match.group(1).strip()
            if not content:
                continue

            # Deeper items belong to their immediate parent, not automatically
            # to the root concept. A section label may open its own first list level.
            if indent > last_list_indent and not last_list_item_is_section:
                continue

            if content.endswith(":"):
                section_name = content.strip("*_ ").rstrip(":").strip().lower()
                list_section = section_name in accepted_sections
                last_list_indent = indent
                last_list_item_is_section = True
                continue

            relation, object_text = self._classify_list_item(content)
            object_text = object_text.strip().rstrip(".,!?;:")
            if relation and object_text:
                facts.append({
                    "subject": current_subject,
                    "relation": relation,
                    "object": object_text,
                    "type": "list_item",
                    "confidence": 0.5,
                })
            last_list_indent = indent
            last_list_item_is_section = False

        if not facts:
            adj_fact = self._extract_adjective_property(text)
            if adj_fact:
                facts.append(adj_fact)
        if not facts:
            verb_fact = self._extract_verb_action(text)
            if verb_fact:
                facts.append(verb_fact)

        return facts

    # «Красное яблоко» / «Огонь горячий» → (яблоко HAS_PROPERTY красный).
    # Срабатывает только на короткой фразе из двух слов, где прилагательное
    # согласовано с существительным (pymorphy3). Без pymorphy3 — молчит,
    # чтобы не плодить ложные факты вроде «хочу → новый».
    _morph = None

    @classmethod
    def _get_morph(cls):
        if cls._morph is None:
            try:
                import pymorphy3
                cls._morph = pymorphy3.MorphAnalyzer()
            except Exception:
                cls._morph = False
        return cls._morph or None

    def _extract_adjective_property(self, text: str) -> Optional[Dict[str, Any]]:
        clean = text.strip().rstrip(".!")
        if clean.lower() in self.SUBJECT_STOP_WORDS:
            return None  # «доброе утро», «добрый день» — приветствия, не факты
        words = re.findall(r"[А-Яа-яЁё-]+", clean)
        if len(words) != 2 or len(re.findall(r"\S+", clean)) != 2:
            return None
        morph = self._get_morph()
        if not morph:
            return None
        for noun_word, adj_word in ((words[0], words[1]), (words[1], words[0])):
            if noun_word.lower() in self.SUBJECT_STOP_WORDS:
                continue
            top = morph.parse(adj_word)[0].tag
            if not ({"ADJF", "ADJS"} & top.grammemes):
                continue  # «кит» формально бывает кратким прилагательным, но это существительное
            for np_ in morph.parse(noun_word):
                if "NOUN" not in np_.tag:
                    continue
                for ap in morph.parse(adj_word):
                    tag = ap.tag
                    if not ({"ADJF", "ADJS"} & tag.grammemes) or {"Apro", "Anum"} & tag.grammemes:
                        continue
                    if tag.number != np_.tag.number:
                        continue
                    if tag.number == "sing" and tag.gender != np_.tag.gender:
                        continue
                    if "ADJF" in tag and tag.case != np_.tag.case:
                        continue
                    if "ADJS" in tag and np_.tag.case != "nomn":
                        continue
                    return {"subject": np_.normal_form, "relation": "HAS_PROPERTY",
                            "object": ap.normal_form, "type": "property", "confidence": 0.6}
        return None

    # ── Глагольные факты и отрицания ────────────────────────────
    _MODAL_CAN = ("может", "могут", "умеет", "умеют", "способен", "способна", "способно", "способны")
    _NEGATION_LEAD = re.compile(r"^(?:нет|неправда|неверно|не так)[,.!:;\s]+", re.IGNORECASE)

    def _words(self, text: str) -> List[str]:
        return re.findall(r"[А-Яа-яЁёA-Za-z-]+", text)

    def _verb_to_action(self, words: List[str]) -> Optional[str]:
        """«дышат воздухом» → «дышать воздухом»: первое слово — глагол в личной форме."""
        morph = self._get_morph()
        if not morph or not words:
            return None
        first = morph.parse(words[0])[0]
        if first.normal_form in ("мочь", "уметь") and len(words) > 1:
            return self._verb_to_action(words[1:])  # «могут двигаться» → «двигаться»
        for p in morph.parse(words[0]):
            if "VERB" in p.tag and ("pres" in p.tag or "past" in p.tag or "futr" in p.tag) \
                    and p.tag.person not in ("1per", "2per") and p.normal_form not in ("быть", "являться", "иметь"):
                return " ".join([p.normal_form] + [w.lower() for w in words[1:]])
            if "INFN" in p.tag:
                return " ".join(w.lower() for w in words)
        return None

    def _is_subject_noun(self, word: str) -> bool:
        morph = self._get_morph()
        if not morph or word.lower() in self.SUBJECT_STOP_WORDS:
            return False
        return any("NOUN" in p.tag and p.tag.case == "nomn" for p in morph.parse(word))

    def _extract_verb_action(self, text: str) -> Optional[Dict[str, Any]]:
        """«Млекопитающие дышат воздухом» → (млекопитающее CAN_DO дышать воздухом)."""
        clean = text.strip().rstrip(".!")
        if "?" in clean or "\n" in clean:
            return None
        words = self._words(clean)
        if not 2 <= len(words) <= 6 or not self._is_subject_noun(words[0]):
            return None
        action = self._verb_to_action(words[1:])
        if not action:
            return None
        return {"subject": words[0], "relation": "CAN_DO", "object": action,
                "type": "action", "confidence": 0.6}

    def _extract_negation(self, text: str) -> Optional[Dict[str, Any]]:
        """«Нет, кит не рыба» → NOT_IS_A; «собака не умеет летать» → NOT_CAN_DO;
        «огонь не холодный» → NOT_HAS_PROPERTY. Только короткие утверждения."""
        clean = self._NEGATION_LEAD.sub("", text.strip()).rstrip(".!")
        if "?" in clean or "\n" in clean or len(clean.split()) > 8:
            return None
        m = re.match(r"^(?P<s>[А-Яа-яЁё][А-Яа-яЁё\- ]*?)\s*(?:[:—–-]\s*)?(?:это\s+)?не\s+(?P<rest>.+)$", clean, re.IGNORECASE)
        if not m:
            return None
        subject = m.group("s").strip()
        rest_words = self._words(m.group("rest"))
        if not rest_words or len(subject.split()) > 3 or subject.lower() in self.SUBJECT_STOP_WORDS:
            return None
        first = rest_words[0].lower()
        morph = self._get_morph()
        relation, obj = None, None
        if first in self._MODAL_CAN and len(rest_words) > 1:
            relation, obj = "NOT_CAN_DO", " ".join(w.lower() for w in rest_words[1:])
        elif first == "является" and len(rest_words) > 1:
            relation, obj = "NOT_IS_A", " ".join(rest_words[1:])
        elif morph:
            parse = morph.parse(rest_words[0])[0]
            lemma = parse.normal_form
            if lemma in {"находиться", "лежать", "располагаться"} and len(rest_words) > 1:
                relation, obj = "NOT_LOCATED_IN", self._strip_leading_preposition(" ".join(w.lower() for w in rest_words[1:]))
            elif lemma in {"вызывать", "приводить"} and len(rest_words) > 1:
                relation, obj = "NOT_CAUSES", self._strip_leading_preposition(" ".join(w.lower() for w in rest_words[1:]))
            else:
                action = self._verb_to_action(rest_words)
                if action:
                    relation, obj = "NOT_CAN_DO", action
                elif len(rest_words) == 1 and {"ADJF", "ADJS"} & parse.tag.grammemes:
                    relation, obj = "NOT_HAS_PROPERTY", parse.normal_form
                elif len(rest_words) <= 5 and all(
                        ({"ADJF", "ADJS", "PRTF", "PRTS", "ADVB"} & morph.parse(w)[0].tag.grammemes)
                        or "CONJ" in morph.parse(w)[0].tag.grammemes
                        for w in rest_words):
                    relation, obj = "NOT_HAS_PROPERTY", " ".join(
                        morph.parse(w)[0].normal_form if "CONJ" not in morph.parse(w)[0].tag.grammemes
                        else w.lower()
                        for w in rest_words
                    )
                elif "NOUN" in parse.tag:
                    relation, obj = "NOT_IS_A", " ".join(rest_words)
                elif len(rest_words) <= 3 and "NOUN" in morph.parse(rest_words[-1])[0].tag and all(
                        {"ADJF", "PRTF"} & morph.parse(w)[0].tag.grammemes for w in rest_words[:-1]):
                    # «рыба не водное млекопитающее», «кит — не живое существо»
                    relation, obj = "NOT_IS_A", " ".join(w.lower() for w in rest_words)
        if not relation:
            return None
        return {"subject": subject, "relation": relation, "object": obj,
                "type": "negation", "confidence": 0.6}

    def _add_to_graph(self, result: Dict[str, Any]) -> None:
        try:
            subject, obj, relation = result.get("subject", ""), result.get("object", ""), result.get("relation", "")
            if not subject or not obj: return
            self.causal_graph.add_edge(subject, obj, relation, confidence=result.get("confidence", 0.6))
            if self._bridge_callback:
                try: status = self._bridge_callback(subject, obj, relation, result.get("confidence", 0.6))
                except Exception as e: print(f"[KE] Мост: {e}")
        except Exception as e: print(f"[KE] Ошибка: {e}"), prefix)
            token = token_match.group(1).lower().rstrip(".") if token_match else ""
            if "." in token or token in abbreviations:
                continue
            return prefix
        return text

    def _definition_from_line(self, line: str) -> Optional[Dict[str, str]]:
        """Extract one explicit definition without crossing a Markdown line."""
        candidate = re.sub(r"^#{1,6}\s*", "", line.strip()).strip()
        if not candidate or re.match(r"^(?:[*+-]|\d+[.)])\s+", candidate):
            return None

        section_labels = {
            "свойства", "свойство", "функции", "действия", "характеристики",
            "особенности", "дополнительно", "описание", "примечание",
            "определение", "применение", "использование", "пример", "примеры",
        }
        for knowledge_type, relation, patterns in self.PATTERNS:
            for pattern in patterns:
                match = re.fullmatch(pattern, candidate, re.IGNORECASE)
                if not match:
                    continue
                subject = match.group(1).strip().strip("*_ ").rstrip(".,!?;:")
                obj = match.group(2).strip().strip("*_ ").rstrip(".,!?;:")
                if (
                    len(subject) <= 1 or len(obj) <= 1
                    or subject.lower() in self.SUBJECT_STOP_WORDS
                    or subject.lower() in section_labels
                    or re.match(r"^не\s", obj, re.IGNORECASE)
                    or not self._is_concept_subject(subject)
                ):
                    continue
                if relation == "IS_A":
                    explicit_copula = bool(re.search(r"\bэто\b", candidate, re.IGNORECASE))
                    obj = re.sub(r"^это\s+", "", obj, count=1, flags=re.IGNORECASE)
                    if not explicit_copula:
                        inferred_relation, inferred_object = self._classify_list_item(obj)
                        if inferred_relation not in {"IS_A", "HAS_PROPERTY", "CAN_DO", "CAUSES", "LOCATED_IN"}:
                            continue
                        relation = inferred_relation
                        obj = inferred_object
                return {
                    "subject": subject,
                    "relation": relation,
                    "object": obj,
                    "type": knowledge_type,
                }
        return None

    def extract_all(self, text: str) -> List[Dict[str, Any]]:
        if not text or not text.strip():
            return []
        text = self._clean_response(self._preprocess_text(text.strip()))
        lines = text.splitlines()

        facts: List[Dict[str, Any]] = []
        current_subject = None
        current_heading_level = None
        list_section = True
        last_list_indent = -1
        last_list_item_is_section = True
        accepted_sections = {
            "свойства", "свойство", "функции", "действия",
            "характеристики", "особенности", "что умеет", "что может",
        }
        known_sections = accepted_sections | {
            "дополнительно", "описание", "примечание", "определение",
            "применение", "использование", "пример", "примеры",
        }

        # Stream through the document: each explicit definition starts a new
        # concept block; following list items belong to that concept until a
        # new section or ordinary prose closes the list.
        fence_char = None
        fence_length = 0
        for line in lines:
            indent = len(line) - len(line.lstrip(" \t"))
            stripped = line.strip()
            fence = re.match(r"^(`{3,}|~{3,})", stripped)
            if fence_char is not None:
                if fence and fence.group(1)[0] == fence_char and len(fence.group(1)) >= fence_length:
                    fence_char = None
                    fence_length = 0
                continue
            if fence:
                fence_char = fence.group(1)[0]
                fence_length = len(fence.group(1))
                continue
            if not stripped:
                continue

            # Negation is evaluated per statement, never as a document-wide
            # short-circuit that could discard facts on neighboring lines.
            statement = re.sub(r"^(?:[*+-]|\d+[.)])\s+", "", stripped)
            heading_prefix = re.match(r"^(#{1,6})\s*(.*)$", statement)
            if heading_prefix:
                statement = heading_prefix.group(2)
            negative = self._extract_negation(statement)
            if negative:
                facts.append(negative)
                current_subject = negative["subject"]
                current_heading_level = len(heading_prefix.group(1)) if heading_prefix else None
                list_section = True
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            definition = self._definition_from_line(stripped)
            if definition:
                current_subject = definition["subject"]
                current_heading_level = len(heading_prefix.group(1)) if heading_prefix else None
                facts.append({**definition, "confidence": 0.6})
                list_section = True
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            if re.match(r"^(?:\*{3,}|_{3,}|-{3,})$", stripped):
                list_section = False
                continue

            heading = re.match(r"^(#{1,6})\s*(.+?)\s*#*$", stripped)
            section_text = heading.group(2).strip() if heading else stripped
            section_text = section_text.strip("*_ ").rstrip(":").strip().lower()
            is_label = section_text in known_sections or (
                stripped.endswith(":")
                and not re.match(r"^(?:[*+-]|\d+[.)])\s+", stripped)
            )
            if heading:
                heading_level = len(heading.group(1))
                starts_concept = (
                    current_subject is None
                    or (
                        current_heading_level is not None
                        and heading_level <= current_heading_level
                    )
                )
                if (
                    starts_concept
                    and section_text not in known_sections
                    and self._is_concept_subject(section_text)
                ):
                    current_subject = section_text
                    current_heading_level = heading_level
                    list_section = True
                    last_list_indent = -1
                    last_list_item_is_section = True
                else:
                    list_section = section_text in accepted_sections
                    last_list_indent = -1
                    last_list_item_is_section = True
                continue
            if is_label:
                list_section = section_text in accepted_sections
                last_list_indent = -1
                last_list_item_is_section = True
                continue

            if not current_subject or not list_section:
                continue

            # Only explicit Markdown list items are facts. Free prose is not
            # silently converted into a property of the current concept.
            item_match = re.match(r"^(?:[*+-]|\d+[.)])\s+(.+)$", stripped)
            if not item_match:
                list_section = False
                continue

            content = item_match.group(1).strip()
            if not content:
                continue

            # Deeper items belong to their immediate parent, not automatically
            # to the root concept. A section label may open its own first list level.
            if indent > last_list_indent and not last_list_item_is_section:
                continue

            if content.endswith(":"):
                section_name = content.strip("*_ ").rstrip(":").strip().lower()
                list_section = section_name in accepted_sections
                last_list_indent = indent
                last_list_item_is_section = True
                continue

            relation, object_text = self._classify_list_item(content)
            object_text = object_text.strip().rstrip(".,!?;:")
            if relation and object_text:
                facts.append({
                    "subject": current_subject,
                    "relation": relation,
                    "object": object_text,
                    "type": "list_item",
                    "confidence": 0.5,
                })
            last_list_indent = indent
            last_list_item_is_section = False

        if not facts:
            adj_fact = self._extract_adjective_property(text)
            if adj_fact:
                facts.append(adj_fact)
        if not facts:
            verb_fact = self._extract_verb_action(text)
            if verb_fact:
                facts.append(verb_fact)

        return facts

    # «Красное яблоко» / «Огонь горячий» → (яблоко HAS_PROPERTY красный).
    # Срабатывает только на короткой фразе из двух слов, где прилагательное
    # согласовано с существительным (pymorphy3). Без pymorphy3 — молчит,
    # чтобы не плодить ложные факты вроде «хочу → новый».
    _morph = None

    @classmethod
    def _get_morph(cls):
        if cls._morph is None:
            try:
                import pymorphy3
                cls._morph = pymorphy3.MorphAnalyzer()
            except Exception:
                cls._morph = False
        return cls._morph or None

    def _extract_adjective_property(self, text: str) -> Optional[Dict[str, Any]]:
        clean = text.strip().rstrip(".!")
        if clean.lower() in self.SUBJECT_STOP_WORDS:
            return None  # «доброе утро», «добрый день» — приветствия, не факты
        words = re.findall(r"[А-Яа-яЁё-]+", clean)
        if len(words) != 2 or len(re.findall(r"\S+", clean)) != 2:
            return None
        morph = self._get_morph()
        if not morph:
            return None
        for noun_word, adj_word in ((words[0], words[1]), (words[1], words[0])):
            if noun_word.lower() in self.SUBJECT_STOP_WORDS:
                continue
            top = morph.parse(adj_word)[0].tag
            if not ({"ADJF", "ADJS"} & top.grammemes):
                continue  # «кит» формально бывает кратким прилагательным, но это существительное
            for np_ in morph.parse(noun_word):
                if "NOUN" not in np_.tag:
                    continue
                for ap in morph.parse(adj_word):
                    tag = ap.tag
                    if not ({"ADJF", "ADJS"} & tag.grammemes) or {"Apro", "Anum"} & tag.grammemes:
                        continue
                    if tag.number != np_.tag.number:
                        continue
                    if tag.number == "sing" and tag.gender != np_.tag.gender:
                        continue
                    if "ADJF" in tag and tag.case != np_.tag.case:
                        continue
                    if "ADJS" in tag and np_.tag.case != "nomn":
                        continue
                    return {"subject": np_.normal_form, "relation": "HAS_PROPERTY",
                            "object": ap.normal_form, "type": "property", "confidence": 0.6}
        return None

    # ── Глагольные факты и отрицания ────────────────────────────
    _MODAL_CAN = ("может", "могут", "умеет", "умеют", "способен", "способна", "способно", "способны")
    _NEGATION_LEAD = re.compile(r"^(?:нет|неправда|неверно|не так)[,.!:;\s]+", re.IGNORECASE)

    def _words(self, text: str) -> List[str]:
        return re.findall(r"[А-Яа-яЁёA-Za-z-]+", text)

    def _verb_to_action(self, words: List[str]) -> Optional[str]:
        """«дышат воздухом» → «дышать воздухом»: первое слово — глагол в личной форме."""
        morph = self._get_morph()
        if not morph or not words:
            return None
        first = morph.parse(words[0])[0]
        if first.normal_form in ("мочь", "уметь") and len(words) > 1:
            return self._verb_to_action(words[1:])  # «могут двигаться» → «двигаться»
        for p in morph.parse(words[0]):
            if "VERB" in p.tag and ("pres" in p.tag or "past" in p.tag or "futr" in p.tag) \
                    and p.tag.person not in ("1per", "2per") and p.normal_form not in ("быть", "являться", "иметь"):
                return " ".join([p.normal_form] + [w.lower() for w in words[1:]])
            if "INFN" in p.tag:
                return " ".join(w.lower() for w in words)
        return None

    def _is_subject_noun(self, word: str) -> bool:
        morph = self._get_morph()
        if not morph or word.lower() in self.SUBJECT_STOP_WORDS:
            return False
        return any("NOUN" in p.tag and p.tag.case == "nomn" for p in morph.parse(word))

    def _extract_verb_action(self, text: str) -> Optional[Dict[str, Any]]:
        """«Млекопитающие дышат воздухом» → (млекопитающее CAN_DO дышать воздухом)."""
        clean = text.strip().rstrip(".!")
        if "?" in clean or "\n" in clean:
            return None
        words = self._words(clean)
        if not 2 <= len(words) <= 6 or not self._is_subject_noun(words[0]):
            return None
        action = self._verb_to_action(words[1:])
        if not action:
            return None
        return {"subject": words[0], "relation": "CAN_DO", "object": action,
                "type": "action", "confidence": 0.6}

    def _extract_negation(self, text: str) -> Optional[Dict[str, Any]]:
        """«Нет, кит не рыба» → NOT_IS_A; «собака не умеет летать» → NOT_CAN_DO;
        «огонь не холодный» → NOT_HAS_PROPERTY. Только короткие утверждения."""
        clean = self._NEGATION_LEAD.sub("", text.strip()).rstrip(".!")
        if "?" in clean or "\n" in clean or len(clean.split()) > 8:
            return None
        m = re.match(r"^(?P<s>[А-Яа-яЁё][А-Яа-яЁё\- ]*?)\s*(?:[:—–-]\s*)?(?:это\s+)?не\s+(?P<rest>.+)$", clean, re.IGNORECASE)
        if not m:
            return None
        subject = m.group("s").strip()
        rest_words = self._words(m.group("rest"))
        if not rest_words or len(subject.split()) > 3 or subject.lower() in self.SUBJECT_STOP_WORDS:
            return None
        first = rest_words[0].lower()
        morph = self._get_morph()
        relation, obj = None, None
        if first in self._MODAL_CAN and len(rest_words) > 1:
            relation, obj = "NOT_CAN_DO", " ".join(w.lower() for w in rest_words[1:])
        elif first == "является" and len(rest_words) > 1:
            relation, obj = "NOT_IS_A", " ".join(rest_words[1:])
        elif morph:
            parse = morph.parse(rest_words[0])[0]
            lemma = parse.normal_form
            if lemma in {"находиться", "лежать", "располагаться"} and len(rest_words) > 1:
                relation, obj = "NOT_LOCATED_IN", self._strip_leading_preposition(" ".join(w.lower() for w in rest_words[1:]))
            elif lemma in {"вызывать", "приводить"} and len(rest_words) > 1:
                relation, obj = "NOT_CAUSES", self._strip_leading_preposition(" ".join(w.lower() for w in rest_words[1:]))
            else:
                action = self._verb_to_action(rest_words)
                if action:
                    relation, obj = "NOT_CAN_DO", action
                elif len(rest_words) == 1 and {"ADJF", "ADJS"} & parse.tag.grammemes:
                    relation, obj = "NOT_HAS_PROPERTY", parse.normal_form
                elif len(rest_words) <= 5 and all(
                        ({"ADJF", "ADJS", "PRTF", "PRTS", "ADVB"} & morph.parse(w)[0].tag.grammemes)
                        or "CONJ" in morph.parse(w)[0].tag.grammemes
                        for w in rest_words):
                    relation, obj = "NOT_HAS_PROPERTY", " ".join(
                        morph.parse(w)[0].normal_form if "CONJ" not in morph.parse(w)[0].tag.grammemes
                        else w.lower()
                        for w in rest_words
                    )
                elif "NOUN" in parse.tag:
                    relation, obj = "NOT_IS_A", " ".join(rest_words)
                elif len(rest_words) <= 3 and "NOUN" in morph.parse(rest_words[-1])[0].tag and all(
                        {"ADJF", "PRTF"} & morph.parse(w)[0].tag.grammemes for w in rest_words[:-1]):
                    # «рыба не водное млекопитающее», «кит — не живое существо»
                    relation, obj = "NOT_IS_A", " ".join(w.lower() for w in rest_words)
        if not relation:
            return None
        return {"subject": subject, "relation": relation, "object": obj,
                "type": "negation", "confidence": 0.6}

    def _add_to_graph(self, result: Dict[str, Any]) -> None:
        try:
            subject, obj, relation = result.get("subject", ""), result.get("object", ""), result.get("relation", "")
            if not subject or not obj: return
            self.causal_graph.add_edge(subject, obj, relation, confidence=result.get("confidence", 0.6))
            if self._bridge_callback:
                try: status = self._bridge_callback(subject, obj, relation, result.get("confidence", 0.6))
                except Exception as e: print(f"[KE] Мост: {e}")
        except Exception as e: print(f"[KE] Ошибка: {e}")