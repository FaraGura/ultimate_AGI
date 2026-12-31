# echo_core/memory_awareness.py
"""
MemoryAwareness — Эхо знает, ЧТО она знает, ОТКУДА и ЧЕГО НЕ знает.

1. Журнал обучения (learning_journal): каждый выученный факт с исходной фразой,
   временем и судьбой (active / rejected). Это автобиографическая память об учёбе.
2. Метавопросы:
   «Что ты запомнила сегодня?»           → список выученного с временем;
   «Откуда ты знаешь, что огонь горячий?» → источник: человек / база / вывод;
   «Что ты не знаешь про кита?»            → пустые «слоты» понятия;
   «Сколько ты знаешь?»                    → объём знаний по источникам.
3. Рассуждение по категориям («нейронные ветви» IS_A):
   «Кит дышит воздухом?» → кит — млекопитающее, млекопитающие дышат → да.
   Частное сильнее общего: «пингвин не летает» перекрывает «птицы летают».
4. Обратные вопросы: «Кто умеет плавать?», «Какие млекопитающие ты знаешь?».
5. Противоречия: новое «кит — рыба» при известном «кит — млекопитающее» замечается.
"""
import re
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize

# отношения, которые вопрос «да/нет» берёт из синтаксического дерева (у старого разбора их нет)
TREE_RELATIONS = {"PART_OF", "SIMILAR_TO", "USED_FOR", "HAS", "CAN_BE", "LOCATED_IN"}
QUESTION_WORDS = {"что", "кто", "как", "где", "когда", "почему", "зачем", "какой", "какая",
                  "какое", "какие", "сколько", "откуда", "куда", "чем", "чему", "кого", "чей"}

_RECENT_RE = re.compile(
    r"(что|чему)\s+(нового\s+)?(ты\s+)?(сегодня\s+|недавно\s+|вчера\s+)?"
    r"(запомнил|выучил|узнал|усвоил|научил)\w*", re.IGNORECASE)
_SOURCE_RE = re.compile(r"^\s*откуда\s+(ты\s+)?(это\s+)?(знаешь|взяла|взял|узнала|узнал)\b[,\s]*(что\s+)?(?P<rest>.*)$",
                        re.IGNORECASE)
_GAPS_RE = re.compile(r"(?:что|чего)\s+ты\s+(?:ещё\s+|еще\s+)?не\s+знаешь\s+(?:про|о|об)\s+(?P<c>.+)$", re.IGNORECASE)
_VOLUME_RE = re.compile(r"(сколько\s+(всего\s+)?(ты\s+)?(знаешь|фактов|помнишь))|(как\s+много\s+ты\s+знаешь)", re.IGNORECASE)
_WHO_CAN_RE = re.compile(r"^\s*(?:кто|что)\s+(?:умеет|может|способен|способна|способны|умеют|могут)\s+(?P<a>.+)$",
                         re.IGNORECASE)
_WHO_VERB_RE = re.compile(r"^\s*(?:кто|что)\s+(?P<a>[А-Яа-яЁё-]+(?:\s+[А-Яа-яЁё-]+){0,3})$", re.IGNORECASE)
_WHICH_KIND_RE = re.compile(
    r"^\s*(?:какие|каких|какое|кто)\s+(?:бывают\s+|такие\s+)?(?P<c>[А-Яа-яЁё-]+)(?:\s+ты\s+знаешь|\s+бывают)?\s*$",
    re.IGNORECASE)
_WHAT_IS_PROP_RE = re.compile(r"^\s*(?:что|кто)\s+(?:бывает|бывают)\s+(?P<p>[А-Яа-яЁё-]+)\s*$", re.IGNORECASE)

_SLOT_QUESTIONS = [
    ("IS_A", "что это такое"),
    ("HAS_PROPERTY", "{какой} {он}"),
    ("CAN_DO", "что {он} умеет"),
    ("LOCATED_IN", "где {он} находится"),
]
_KAKOY = {"masc": ("какой", "он"), "femn": ("какая", "она"), "neut": ("какое", "оно"), "plur": ("какие", "они")}


class MemoryAwareness:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self._ensure_journal()
        try:
            self._migrate_modal_actions()
        except Exception as e:
            core.logger.error(f"[Awareness] миграция «мочь …» не удалась: {e}")

    # ─── Журнал обучения ─────────────────────────────────────────
    def _ensure_journal(self):
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS learning_journal (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL,
                   method TEXT, source_text TEXT, status TEXT DEFAULT 'active',
                   created REAL NOT NULL, updated REAL)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_journal_subject ON learning_journal(subject)")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_journal_created ON learning_journal(created)")

    def _migrate_modal_actions(self):
        """Однократно: «может мочь двигаться» → «может двигаться» (ошибка разбора «могут …»)."""
        if self.db.fetchone("SELECT 1 FROM persistent_state WHERE key='migr_modal_v1'"):
            return
        fixed = 0
        for subj, obj in self.db.fetchall(
                "SELECT source_concept, target_concept FROM causal_edges WHERE relation_type IN ('CAN_DO','NOT_CAN_DO') "
                "AND (target_concept LIKE 'мочь %' OR target_concept LIKE 'уметь %')"):
            new = obj.split(" ", 1)[1]
            self.db.execute("UPDATE OR IGNORE causal_edges SET target_concept=? WHERE source_concept=? AND target_concept=?",
                            (new, subj, obj))
            self.db.execute("DELETE FROM causal_edges WHERE source_concept=? AND target_concept=?", (subj, obj))
            fixed += 1
        for subj, rel, obj in self.db.fetchall(
                "SELECT subject, relation, object FROM learning_journal WHERE relation IN ('CAN_DO','NOT_CAN_DO') "
                "AND (object LIKE 'мочь %' OR object LIKE 'уметь %')"):
            self.db.execute("UPDATE learning_journal SET object=? WHERE subject=? AND relation=? AND object=?",
                            (obj.split(" ", 1)[1], subj, rel, obj))
        for edge_id, obj in self.db.fetchall(
                "SELECT edge_id, target_node_id FROM graph_edges WHERE relation_type IN ('CAN_DO','NOT_CAN_DO') "
                "AND provenance LIKE '%teach%' AND (target_node_id LIKE 'мочь %' OR target_node_id LIKE 'уметь %')"):
            self.db.execute("UPDATE graph_edges SET target_node_id=? WHERE edge_id=?", (obj.split(" ", 1)[1], edge_id))
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES ('migr_modal_v1', ?)", (str(fixed),))

    def record(self, subject: str, relation: str, obj: str, method: str, source_text: Optional[str]):
        now = time.time()
        row = self.db.fetchone(
            "SELECT id, method FROM learning_journal WHERE subject=? AND relation=? AND object=? AND status='active'",
            (subject, relation, obj))
        if row:
            if method == "user" and row[1] == "ai_teacher":
                # Подтверждение человеком сохраняет происхождение от ИИ-учителя,
                # но снимает факт из списка непроверенных знаний.
                self.db.execute(
                    "UPDATE learning_journal SET method='confirmed_ai', updated=? WHERE id=?",
                    (now, row[0]))
            else:
                self.db.execute("UPDATE learning_journal SET updated=? WHERE id=?", (now, row[0]))
            return
        self.db.execute(
            "INSERT INTO learning_journal (subject, relation, object, method, source_text, status, created, updated) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (subject, relation, obj, method, (source_text or "")[:300], now, now))

    def observations(self, subject: str, relation: str, obj: Optional[str] = None,
                     limit: int = 12) -> List[Dict]:
        """Доступные исходные фразы для факта или отношения из текущего журнала."""
        query = (
            "SELECT method, source_text, created FROM learning_journal "
            "WHERE subject=? AND relation=? AND status IN ('active','confirmed') "
            "AND method IN ('user','ai_teacher','confirmed_ai','tester')"
        )
        params = [normalize(subject), relation]
        if obj is not None:
            query += " AND object=?"
            params.append(normalize(obj))
        query += " ORDER BY created DESC LIMIT ?"
        params.append(max(1, int(limit)))
        rows = self.db.fetchall(query, tuple(params))
        return [
            {"method": method or "", "source_text": source_text or "",
             "created": float(created) if created is not None else None}
            for method, source_text, created in rows
        ]

    def mark(self, subject: str, relation: str, obj: str, status: str):
        self.db.execute(
            "UPDATE learning_journal SET status=?, updated=? WHERE subject=? AND relation=? AND object=? AND status='active'",
            (status, time.time(), subject, relation, obj))

    # ─── Доступ к фактам ─────────────────────────────────────────
    def _lemma_key(self, text: str) -> Tuple[str, ...]:
        return tuple(normalize(self.core._lemmatize_word(w)) for w in re.findall(r"[А-Яа-яЁёA-Za-z-]+", text or ""))

    def facts(self, concept: str) -> List[Dict]:
        """Надёжные факты о понятии (как их видит ответчик): от человека, из внешней базы
        или с высокой уверенностью. Отвергнутые не попадают."""
        result = self.core.memory.query(concept, query_type="fact") or {}
        out = []
        journal = {(normalize(a), r, normalize(o)) for a, r, o in self.db.fetchall(
            "SELECT subject, relation, object FROM learning_journal WHERE status='active' AND (subject=? OR object=?)",
            (normalize(concept), normalize(concept)))}
        for f in result.get("facts", []):
            rel = (f.get("relation") or "").upper()
            if rel == "ENABLES":
                rel = "CAN_DO"
            prov = str(f.get("provenance", ""))
            conf = float(f.get("confidence", 0.5))
            in_journal = (normalize(f.get("source", "")), rel, normalize(f.get("target", ""))) in journal
            if in_journal and conf >= 0.3:
                pass  # выучено в журнале (от человека или ИИ-учителя) и не отвергнуто
            elif "local_llm_teacher" in prov and conf >= 0.3:
                pass  # факты от ИИ-учителя участвуют в рассуждении, источник помнится в журнале
            elif not ("external_db" in prov or "user_teaching" in prov) and conf < 0.85:
                continue
            out.append({**f, "relation": rel})
        return out

    def _out(self, concept: str, relation: str) -> List[Dict]:
        c = normalize(concept)
        return [f for f in self.facts(concept) if normalize(f["source"]) == c and f["relation"] == relation]

    def _in(self, target: str, relation: str) -> List[Dict]:
        t = normalize(target)
        return [f for f in self.facts(target) if normalize(f["target"]) == t and f["relation"] == relation
                and normalize(f["source"]) != t]

    def ancestors(self, concept: str, depth: int = 3) -> List[Tuple[str, List[str]]]:
        """Категории понятия по цепочке IS_A: [(категория, путь)], ближние первыми."""
        start = normalize(concept)
        seen, frontier, out = {start}, [(start, [start])], []
        for _ in range(depth):
            nxt = []
            for node, path in frontier:
                for f in self._out(node, "IS_A")[:8]:
                    parent = normalize(f["target"])
                    if parent in seen or self.core._same_lemma(parent, node):
                        continue
                    seen.add(parent)
                    out.append((parent, path + [parent]))
                    nxt.append((parent, path + [parent]))
            frontier = nxt
        return out

    def _has(self, concept: str, relation: str, obj: str) -> bool:
        key = self._lemma_key(obj)
        return any(self._lemma_key(f["target"]) == key for f in self._out(concept, relation))

    # ─── Вопрос «да/нет» с выводом по категориям ─────────────────
    def conflicting_evidence(self, subject: str, relation: str, obj: str) -> Optional[Dict]:
        """Ищет обе полярности одного утверждения на одном уровне специфичности."""
        subj = self.core._canonical_concept(subject)
        target_key = self._lemma_key(obj)
        chain = [(subj, [subj])] + self.ancestors(subj)
        for node, path in chain:
            positive = [
                fact for fact in self._out(node, relation)
                if self._lemma_key(fact.get("target", "")) == target_key
            ]
            negative = [
                fact for fact in self._out(node, "NOT_" + relation)
                if self._lemma_key(fact.get("target", "")) == target_key
            ]
            if positive and negative:
                return {
                    "node": node,
                    "path": path,
                    "positive": positive,
                    "negative": negative,
                }
        return None

    def judge(self, subject: str, relation: str, obj: str) -> Tuple[Optional[bool], List[str], bool]:
        """Возвращает (ответ, цепочка, это_вывод). Ближайшее знание побеждает:
        частное правило сильнее общего; равносильные противоположные сведения дают неопределённость."""
        subj = self.core._canonical_concept(subject)
        chain = [(subj, [subj])] + self.ancestors(subj)
        target = normalize(obj)
        for node, path in chain:
            inherited_positive = (
                relation == "IS_A" and node != subj
                and self.core._same_lemma(node, target)
            )
            positive = inherited_positive or self._has(node, relation, obj)
            negative = self._has(node, "NOT_" + relation, obj)
            if positive and negative:
                return None, path, node != subj
            if negative:
                return False, path, node != subj
            if positive:
                return True, path, node != subj
        return None, [], False

    def _parse_yes_no(self, text: str) -> Optional[Tuple[str, str, str]]:
        t = text.strip().rstrip("?").strip()
        t = re.sub(r"^(а|и|правда\s+ли|верно\s+ли|разве)[,\s]+", "", t, flags=re.IGNORECASE)
        words = t.split()
        if not words or words[0].lower() in QUESTION_WORDS or len(words) > 7:
            return None
        # «Дышит ли кит воздухом?», «Является ли кит рыбой?», «Находится ли рыба в воде?»
        m = re.match(r"^([А-Яа-яЁё-]+)\s+ли\s+(.+)$", t, re.IGNORECASE)
        morph = self.core._get_morph_safe()
        if m and morph:
            head = m.group(1)
            words = m.group(2).split()
            # подлежащее — ведущие слова в именительном падеже: «живое существо», «кит»
            k = 0
            while k < len(words) and k < 3 and any(p.tag.case == "nomn" and p.tag.POS in ("NOUN", "ADJF")
                                                   for p in morph.parse(words[k])[:3]):
                k += 1
            if k == 0:
                k = 1
            subj, rest_words = " ".join(words[:k]), words[k:]
            rest = " ".join(rest_words)
            lemma = morph.parse(head)[0].normal_form
            if lemma == "являться" and rest_words:
                return subj, "IS_A", self._nominative(rest_words)
            if lemma == "находиться" and rest_words:
                place = rest_words[1:] if rest_words[0].lower() in ("в", "на", "во") else rest_words
                return subj, "LOCATED_IN", " ".join(place)
            if lemma in ("мочь", "уметь") and rest:
                return subj, "CAN_DO", rest
            action = self.core.knowledge_extractor._verb_to_action([head] + rest_words)
            if action:
                return subj, "CAN_DO", action
        t = re.sub(r"\s+ли\b", "", t, flags=re.IGNORECASE)
        # по синтаксическому дереву — то же чтение, что и для утверждений (speech/reader.py):
        # «Крыло часть тела?», «У кошки есть хвост?», «Рыба живёт в воде?»
        tree = self._read_question(t)
        if tree and tree[1].replace("NOT_", "") in TREE_RELATIONS:
            return tree
        facts = self.core.knowledge_extractor.extract_all(t)
        if facts:
            f = facts[0]
            return f["subject"], f["relation"], f["object"]  # NOT_ сохраняем: вопрос может быть отрицательным
        morph = self.core._get_morph_safe()
        ws = re.findall(r"[А-Яа-яЁё-]+", t)
        if morph and len(ws) == 2 and all(any("NOUN" in p.tag and p.tag.case == "nomn" for p in morph.parse(w)) for w in ws):
            return ws[0], "IS_A", ws[1]
        # «Собака живое существо?», «Кит водное животное?» — понятие из прилагательного и существительного
        if morph and 3 <= len(ws) <= 4 and any("NOUN" in p.tag and p.tag.case == "nomn" for p in morph.parse(ws[0])) \
                and any("NOUN" in p.tag and p.tag.case == "nomn" for p in morph.parse(ws[-1])) \
                and all(any(p.tag.POS in ("ADJF", "PRTF") and p.tag.case == "nomn" for p in morph.parse(w)) for w in ws[1:-1]):
            return ws[0], "IS_A", " ".join(w.lower() for w in ws[1:])
        return None

    def _read_question(self, t: str) -> Optional[Tuple[str, str, str]]:
        try:
            from speech import syntax
            if not syntax.available():
                return None
            if getattr(self.core, "_reader", None) is None:
                from speech.reader import Reader
                morph = self.core._get_morph_safe()
                if morph is None:
                    return None
                self.core._reader = Reader(morph)
            triples = self.core._reader.read(t.strip() + ".")
        except Exception:
            return None
        return triples[0] if triples else None

    def _form(self, word: str, *grammemes: str) -> str:
        """Склоняет однословное понятие: _form("кит", "accs") → «кита»."""
        morph = self.core._get_morph_safe()
        if not morph or " " in word.strip():
            return word
        for p in morph.parse(word):
            if "NOUN" in p.tag:
                f = p.inflect(set(grammemes))
                return f.word if f else word
        return word

    def _nominative(self, words: List[str]) -> str:
        """«живым существом» → «живое существо», «рыбой» → «рыба»."""
        morph = self.core._get_morph_safe()
        if not morph:
            return " ".join(words)
        noun = None
        for w in words:
            for p in morph.parse(w):
                if "NOUN" in p.tag:
                    noun = p
                    break
        out = []
        for w in words:
            p = morph.parse(w)[0]
            if "NOUN" in p.tag or not noun:
                out.append(p.normal_form)
            else:
                want = {"nomn", noun.tag.number or "sing"}
                if noun.tag.number != "plur" and noun.tag.gender:
                    want.add(noun.tag.gender)
                f = p.inflect(want)
                out.append(f.word if f else p.normal_form)
        return normalize(" ".join(out))

    def _say(self, subject: str, relation: str, obj: str, positive: bool = True) -> str:
        if relation == "IS_A":
            return f"{subject} — {'это ' if positive else 'не '}{obj}"
        if relation == "CAN_DO":
            return f"{subject} {'может' if positive else 'не может'} {obj}"
        if relation == "HAS_PROPERTY":
            text = self.core._fact_to_text({"source": subject, "relation": relation, "target": obj})
            return text if positive else text.replace(" — ", " — не ", 1)
        return self.core._fact_to_text({"source": subject, "relation": relation, "target": obj})

    def answer_yes_no(self, text: str) -> Optional[str]:
        parsed = self._parse_yes_no(text)
        if not parsed:
            return None
        subject, relation, obj = parsed
        negated = relation.startswith("NOT_")  # «Растение не может двигаться?»
        relation = relation[4:] if negated else relation
        subj = self.core._canonical_concept(subject)
        obj_n = normalize(self.core._lemmatize_word(obj)) if relation == "IS_A" and " " not in obj.strip() else normalize(obj)
        verdict, path, inferred = self.judge(subj, relation, obj_n)
        conflict = self.conflicting_evidence(subj, relation, obj_n)
        if conflict:
            if hasattr(self.core, "_note"):
                self.core._note("epistemic_conflict", [{
                    "s": subj, "rel": relation, "o": obj_n,
                    "node": conflict["node"], "path": conflict["path"],
                }])
            known = self._say(subj, relation, obj_n, True)
            return (
                f"В моей памяти есть два несовместимых сведения: «{known}» "
                "и противоположное утверждение. Пока я не могу выбрать одно. "
                "Они относятся к одним и тем же условиям?"
            )
        if verdict is None:
            self.core._note("admit") if hasattr(self.core, "_note") else None
        elif hasattr(self.core, "_note"):
            self.core._note("inheritance" if inferred else "fact_lookup",
                            [{"s": subj, "rel": relation, "o": obj_n, "verdict": verdict, "path": path}])
        if negated and verdict is not None:
            # спросили «не …?»: если «не» верно — «Да», иначе «Нет»
            core = self._say(subj, relation, obj_n, verdict)
            return ("Да" if not verdict else "Нет") + f": {core}." + (" Я вывела это сама." if inferred else "")
        if verdict is None:
            # Вывод по значению слова: «Слон большой?» при «слон огромный» → да;
            # «Лёд горячий?» при «лёд холодный» → нет (speech/meanings.py).
            u = getattr(self.core, "understanding", None)
            if u is not None and getattr(u, "meanings", None) is not None:
                m = u.meanings.judge_by_meaning(subj, relation, obj_n)
                if m is not None:
                    return m
            if not self.facts(subj):
                return f"Не знаю — про {self._form(subj, 'accs')} я пока ничего не знаю. Расскажешь?"
            return f"Не знаю. Про {self._form(subj, 'accs')} мне такого не рассказывали. Расскажешь?"
        holder = path[-1] if path else subj
        if not inferred:
            return ("Да" if verdict else "Нет") + f": {self._say(subj, relation, obj_n, verdict)}."
        steps = [f"{path[i]} — это {path[i + 1]}" for i in range(len(path) - 1)]
        if relation == "IS_A":
            reason = ", ".join(steps)
        else:
            reason = ", ".join(steps) + f", а {self._say(holder, relation, obj_n, verdict)}"
        return ("Да" if verdict else "Нет") + f". Я вывела это сама: {reason}."

    # ─── Обратные вопросы ────────────────────────────────────────
    def answer_reverse(self, text: str) -> Optional[str]:
        t = text.strip().rstrip("?").strip()
        relation, target = None, None
        m = _WHO_CAN_RE.match(t)
        morph = self.core._get_morph_safe()
        if m and morph and "INFN" in morph.parse(m.group("a").split()[0])[0].tag:
            # «Кто умеет плавать?» — обратный вопрос; «Что умеет птица?» — прямой, не наш
            relation, target = "CAN_DO", m.group("a").lower()
        if not relation:
            m = _WHAT_IS_PROP_RE.match(t)
            if m:
                relation, target = "HAS_PROPERTY", normalize(self.core._lemmatize_word(m.group("p")))
        if not relation:
            m = _WHO_VERB_RE.match(t)
            if m:
                words = m.group("a").split()
                action = self.core.knowledge_extractor._verb_to_action(words)
                if action and action.split()[0] not in ("мочь", "уметь", "знать", "значить", "делать", "быть") \
                        and words[0].lower() not in ("такой", "такая", "такое", "такие", "ты", "я"):
                    relation, target = "CAN_DO", action
        if not relation:
            m = _WHICH_KIND_RE.match(t)
            if m and m.group("c").lower() not in ("ты", "я", "такой", "такая", "такое"):
                relation, target = "IS_A", normalize(self.core._lemmatize_word(m.group("c")))
        if not relation:
            return None
        direct = [normalize(f["source"]) for f in self._in(target, relation)]
        direct = list(dict.fromkeys(direct))
        inherited = []
        if relation != "IS_A":
            for cat in direct:
                for f in self._in(cat, "IS_A")[:6]:
                    s = normalize(f["source"])
                    if s not in direct and s not in inherited and not self._has(s, "NOT_" + relation, target):
                        inherited.append(s)
        if hasattr(self.core, "_note"):
            claims = [{"s": d, "rel": relation, "o": target, "verdict": True, "path": [d]} for d in direct[:5]]
            claims += [{"s": d, "rel": relation, "o": target, "verdict": True,
                        "path": [d] + [c for c in direct if self._has(d, "IS_A", c)][:1]} for d in inherited[:3]]
            self.core._note("reverse_lookup" if direct else "admit", claims)
        if not direct:
            what = {"CAN_DO": f"кто умеет {target}", "HAS_PROPERTY": f"что бывает {target}",
                    "IS_A": f"кто относится к «{target}»"}[relation]
            return f"Я пока не знаю, {what}. Расскажешь?"
        plural = [self._form(d, "plur", "nomn") for d in direct[:10]]
        if relation == "IS_A":
            answer = f"Из {self._form(target, 'plur', 'gent')} я знаю: {', '.join(direct[:10])}."
        elif relation == "CAN_DO":
            answer = f"{target.capitalize()} умеют: {', '.join(plural)}."
        else:
            answer = f"{target.capitalize()} бывают: {', '.join(plural)}."
        if inherited:
            answer += f" А значит, и {', '.join(inherited[:8])} — по своей категории."
        return answer

    # ─── Метапамять ──────────────────────────────────────────────
    def _when(self, ts: float) -> str:
        d = datetime.fromtimestamp(ts)
        today = datetime.now().date()
        if d.date() == today:
            day = "сегодня"
        elif (today - d.date()).days == 1:
            day = "вчера"
        else:
            day = d.strftime("%d.%m.%Y")
        return f"{day} в {d.strftime('%H:%M')}"

    def recent(self, text: str) -> Optional[str]:
        if not _RECENT_RE.search(text):
            return None
        low = text.lower()
        since, label = 0.0, "за всё время"
        if "сегодня" in low:
            since, label = datetime.combine(datetime.now().date(), datetime.min.time()).timestamp(), "сегодня"
        elif "вчера" in low:
            y = datetime.now().date().toordinal() - 1
            since = datetime.combine(datetime.fromordinal(y).date(), datetime.min.time()).timestamp()
            label = "со вчерашнего дня"
        rows = self.db.fetchall(
            "SELECT subject, relation, object, created, method FROM learning_journal "
            "WHERE status='active' AND created >= ? AND method NOT IN ('innate','self_formed') "
            "ORDER BY created DESC LIMIT 12", (since,))
        total = self.db.fetchone(
            "SELECT COUNT(*) FROM learning_journal WHERE status='active' AND created >= ? "
            "AND method NOT IN ('innate','self_formed')", (since,))[0]
        rejected = self.db.fetchone(
            "SELECT COUNT(*) FROM learning_journal WHERE status='rejected' AND updated >= ?", (since,))[0]
        if not rows:
            return f"{label.capitalize()} я ничего нового не запомнила." + (
                f" Зато исправила {rejected} ошибочных факта." if rejected else "")
        items = [f"{self._say(s, r.replace('NOT_', ''), o, not r.startswith('NOT_'))} "
                 f"({datetime.fromtimestamp(c).strftime('%H:%M')}{', от ИИ' if m == 'ai_teacher' else ''})"
                 for s, r, o, c, m in reversed(rows)]
        head = f"{label.capitalize()} я запомнила {total} {self._plural(total, 'факт', 'факта', 'фактов')}"
        answer = head + ": " + "; ".join(items) + "."
        if total > len(rows):
            answer += f" Показала последние {len(rows)}."
        if rejected:
            answer += f" И исправила {rejected} {self._plural(rejected, 'ошибку', 'ошибки', 'ошибок')}."
        return answer

    @staticmethod
    def _plural(n: int, one: str, few: str, many: str) -> str:
        if n % 10 == 1 and n % 100 != 11:
            return one
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return few
        return many

    def source_of(self, text: str) -> Optional[str]:
        m = _SOURCE_RE.match(text.strip().rstrip("?"))
        if not m:
            return None
        rest = m.group("rest").strip()
        if rest:
            parsed = self._parse_yes_no(rest)
            u = getattr(self.core, "understanding", None)
            causal = u.parse_causal(rest) if u is not None and re.search(
                r"\b(от|из-за|при|потому что|помога\w+|да[ёе]т|дают|вызыва\w+)\b", rest.lower()) else None
            if causal:
                parsed = (causal[1], causal[0], causal[2])
        else:
            last = self.core._last_statement or {}
            parsed = (last.get("source"), last.get("relation"), last.get("target")) if last.get("source") else None
        if not parsed:
            return "Не поняла, о каком знании ты спрашиваешь. Спроси, например: «Откуда ты знаешь, что огонь горячий?»"
        subject, relation, obj = parsed
        subj = self.core._canonical_concept(subject)
        key = self._lemma_key(obj)
        positive_rel = relation[4:] if relation.startswith("NOT_") else relation
        rows = self.db.fetchall(
            "SELECT relation, object, method, source_text, created, updated FROM learning_journal "
            "WHERE subject=? AND status='active' ORDER BY created DESC", (subj,))
        for rel, o, method, src, created, updated in rows:
            if rel == relation and self._lemma_key(o) == key:
                if method == "confirmed_ai":
                    return f"Сначала это рассказал ИИ-учитель, а ты подтвердил(а) {self._when(updated or created)}. Теперь я в этом уверена."
                if method == "ai_teacher":
                    self.core._last_statement = {"source": subj, "target": o, "relation": rel}
                    return (f"Это мне рассказал ИИ-учитель {self._when(created)}. "
                            "Доверяю этому меньше, чем твоим словам: подтверди «да», если это верно.")
                if method == "innate":
                    return ("Это часть моей подкорки — основ, которые в меня заложили с самого начала, "
                            "чтобы я могла понимать мир и людей. Если это неверно — поправь меня.")
                if method == "self_formed":
                    why = src.split(": ", 1)[1] if src and ": " in src else ""
                    return (f"Это моё собственное мнение — я пришла к нему {self._when(created)}"
                            + (f": {why}" if why else "") + ".")
                if method == "induction":
                    basis = ""
                    if src and "(" in src and ")" in src:
                        basis = f" ({src[src.index('(') + 1:src.index(')')]})"
                    return (f"Это мой собственный вывод: я заметила общее у примеров{basis}, спросила тебя, "
                            f"и ты подтвердил(а) {self._when(created)}, что это общее правило.")
                quote = f" Ты написал(а): «{src}»." if src else ""
                return f"Это я узнала от тебя {self._when(created)}.{quote}"
        verdict, path, inferred = self.judge(subj, positive_rel, obj)
        if verdict is not None and inferred:
            steps = ", ".join(f"{path[i]} — это {path[i + 1]}" for i in range(len(path) - 1))
            last = self._say(path[-1], relation, obj, verdict) if relation != "IS_A" else ""
            return ("Мне этого прямо не говорили — я вывела это сама: " + steps
                    + (f", а {last}" if last else "") + ".")
        for f in self.facts(subj):
            if f["relation"] == relation and self._lemma_key(f["target"]) == key:
                prov = str(f.get("provenance", ""))
                if "local_llm_teacher" in prov:
                    return "Это мне рассказал ИИ-учитель. Доверяю этому меньше, чем твоим словам."
                if "external_db" in prov:
                    return "Это из базы общих знаний (ConceptNet), которую в меня загрузили. Сама я это не проверяла."
                if "user_teaching" in prov or f.get("store") == "causal_edges":
                    return "Этому меня научил человек в разговоре, но точное время я тогда ещё не записывала."
                return "Это из моей памяти, но источник я не помню. Отношусь к этому осторожно."
        return f"Я не уверена, что знаю это. В памяти нет такого факта про {subj}."

    def gaps(self, text: str) -> Optional[str]:
        m = _GAPS_RE.search(text.strip().rstrip("?"))
        if not m:
            return None
        concept = self.core._canonical_concept(m.group("c"))
        known = {f["relation"] for f in self._out(concept, "IS_A") + self._out(concept, "HAS_PROPERTY")
                 + self._out(concept, "CAN_DO") + self._out(concept, "LOCATED_IN")}
        if not self.facts(concept):
            return f"Про {self._form(concept, 'accs')} я не знаю вообще ничего. Начни с главного: что это такое?"
        morph = self.core._get_morph_safe()
        kakoy, on = _KAKOY["masc"]
        if morph:
            tag = morph.parse(concept)[0].tag
            kakoy, on = _KAKOY.get("plur" if tag.number == "plur" else (tag.gender or "masc"), _KAKOY["masc"])
        missing = [q.format(какой=kakoy, он=on) for rel, q in _SLOT_QUESTIONS if rel not in known]
        if not missing:
            return f"Про {self._form(concept, 'accs')} я знаю основное: что это, какое оно, что умеет и где бывает. Но наверняка есть ещё много нового."
        if len(missing) > 1:
            listing = ", ".join(missing[:-1]) + " и " + missing[-1]
        else:
            listing = missing[0]
        return f"Про {self._form(concept, 'accs')} я не знаю: {listing}. Расскажешь?"

    def volume(self, text: str) -> Optional[str]:
        if not _VOLUME_RE.search(text):
            return None
        taught = self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active' "
                                  "AND method NOT IN ('innate','self_formed','ai_teacher')")[0]
        from_ai = self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active' AND method='ai_teacher'")[0]
        innate = self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active' AND method='innate'")[0]
        corrected = self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='rejected'")[0]
        user_edges = self.db.fetchone(
            "SELECT COUNT(*) FROM graph_edges WHERE provenance LIKE '%user_teaching%' "
            "AND (status IS NULL OR status NOT IN ('rejected','outdated','superseded'))")[0]
        external = self.db.fetchone(
            "SELECT COUNT(*) FROM graph_edges WHERE provenance LIKE '%external_db%'")[0]
        laws = self.db.fetchone("SELECT COUNT(*) FROM survival_matrix")[0]
        return (f"От тебя я выучила {taught} {self._plural(taught, 'факт', 'факта', 'фактов')}"
                + (f", от ИИ-учителя — {from_ai}" if from_ai else "")
                + (f", и исправила {corrected}" if corrected else "")
                + (f". Ещё {innate} — моя подкорка, заложенная с начала" if innate else "")
                + f". А во мне {external} связей из общей базы знаний и {laws} законов-выводов. "
                  "Но знать — не то же, что понимать: я уверена только в том, чему меня научили и что я проверила.")

    def handle(self, text: str) -> Optional[str]:
        for fn in (self.recent, self.source_of, self.gaps, self.volume):
            answer = fn(text)
            if answer:
                return answer
        return None

    # ─── Противоречия ────────────────────────────────────────────
    def contradiction_note(self, fact: Dict) -> Optional[str]:
        subj, rel, obj = fact["source"], fact["relation"], fact["target"]
        if rel != "IS_A":
            return None
        others = [normalize(f["target"]) for f in self._out(subj, "IS_A")
                  if not self.core._same_lemma(f["target"], obj)]
        rows = self.db.fetchall(
            "SELECT object FROM learning_journal WHERE subject=? AND relation='IS_A' AND status='active' AND object<>?",
            (subj, obj))
        taught = [normalize(r[0]) for r in rows]
        conflicts = []
        for other in taught + [o for o in others if o in taught]:
            if other in conflicts:
                continue
            related = any(self.core._same_lemma(a, other) for a, _ in self.ancestors(obj)) or \
                      any(self.core._same_lemma(a, obj) for a, _ in self.ancestors(other))
            if not related:
                conflicts.append(other)
        if not conflicts:
            return None
        return (f" Но раньше ты говорил(а), что {subj} — это {', '.join(conflicts[:3])}. "
                f"Если что-то из этого неверно, поправь меня: «{subj.capitalize()} не {obj}».")
