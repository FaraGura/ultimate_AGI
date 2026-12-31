# echo_core/understanding.py
"""
Understanding — слой понимания Эхо.

Раньше каждая реплика шла по цепочке рефлексов «похоже на факт? похоже на вопрос?»,
а всё непонятное падало в словарь ассоциаций («дело связано с: деть, вещь…»).
Здесь реплика сначала превращается в СМЫСЛ:

  • кто о ком говорит (о себе, об Эхо, о мире) — по местоимениям и лицу глагола;
  • что человек делает: здоровается, делится чувством, говорит, что ему нравится,
    спрашивает «почему» или «что будет, если»;
  • как это оценить — по её же знаниям: «усталость — неприятное», «отдых помогает от усталости».

Смысл меняет её внутреннее состояние (Affect: настроение и силы с запомненными причинами),
пополняет модель собеседника и модель себя, а ответ выводится из знаний и состояния,
а не берётся из заготовок. Чего она не знает — о том честно спрашивает и запоминает ответ.

Всё — без языковых моделей: морфология (pymorphy3), граф фактов и журнал обучения.
"""
import json
import re
import time
from collections import deque
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from echo_core.causal_graph import normalize
from speech.semantics import Prop
from echo_core.temporal_reasoner import TemporalReasoner

USER_NODE = "собеседник"
PRONOUNS_1 = {"я", "мне", "меня", "мной", "мой", "моя", "моё", "мои"}
PRONOUNS_2 = {"ты", "тебе", "тебя", "тобой", "твой", "твоя", "твоё", "твои"}
LIKE_VERBS = {"нравиться": 1, "любить": 1, "обожать": 1, "ненавидеть": -1, "терпеть": 0}
CAUSE_VERB_BLACKLIST = {"отличаться", "зависеть", "отказаться", "отказываться", "уйти", "уходить", "убежать",
                        "убегать", "защищать", "защитить", "прятаться", "получить", "получать", "узнать",
                        "узнавать", "отличить", "избавиться", "избавляться", "помогать", "помочь", "устать",
                        "уставать", "отдыхать", "отдохнуть", "освободиться", "оторваться"}
CONTENT_POS = {"NOUN", "VERB", "INFN", "ADJF", "ADJS", "PRTF", "PRTS"}
WORD_RE = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)?")


class Affect:
    """Настроение и силы Эхо. Меняются от событий разговора и обучения, у каждого
    изменения есть запомненная причина — поэтому на «как дела?» она отвечает правду."""
    KEY = "affect_v1"

    def __init__(self, core):
        self.core = core
        self.valence, self.energy = 0.1, 1.0
        self.causes: deque = deque(maxlen=8)
        self.updated = time.time()
        self._load()

    def _load(self):
        row = self.core.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (self.KEY,))
        if row and row[0]:
            try:
                d = json.loads(row[0])
                self.valence, self.energy = float(d.get("valence", 0.1)), float(d.get("energy", 1.0))
                self.causes.extend(d.get("causes", []))
                self.updated = float(d.get("updated", time.time()))
            except Exception:
                pass
        self.tick()

    def save(self):
        self.core.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)", (self.KEY, json.dumps(
            {"valence": round(self.valence, 3), "energy": round(self.energy, 3), "causes": list(self.causes),
             "updated": self.updated}, ensure_ascii=False)))

    def tick(self):
        """Со временем эмоции затухают, а силы восстанавливаются."""
        now = time.time()
        hours = max(0.0, (now - self.updated) / 3600)
        if hours > 0:
            self.valence *= 0.5 ** (hours / 0.75)
            self.energy = min(1.0, self.energy + 0.15 * hours)
        self.updated = now
        self._apply()

    def feel(self, delta: float, reason: str):
        self.tick()
        self.valence = max(-1.0, min(1.0, self.valence + delta))
        if reason:
            self.causes.append([reason, time.time(), round(delta, 3)])
        self._apply()
        self.save()

    def drain(self, amount: float):
        self.energy = max(0.0, self.energy - amount)
        self._apply()

    def rest(self):
        self.energy = 1.0
        self.causes.append(["я поспала и отдохнула", time.time(), 0.1])
        self.valence = max(self.valence, 0.1)
        self._apply()
        self.save()

    def mood(self) -> Tuple[str, str]:
        """(ключ для интерфейса, как это звучит по-русски)"""
        if self.energy < 0.3:
            return "tired", "немного устала"
        if self.valence > 0.35:
            return "inspired", "радостно"
        if self.valence > 0.12:
            return "playful", "хорошо"
        if self.valence < -0.3:
            return "sad", "грустно"
        if self.valence < -0.1:
            return "calm", "немного не по себе"
        return "curious", "спокойно и любопытно"

    def recent_causes(self, hours: float = 6.0, limit: int = 2) -> List[Tuple[str, float]]:
        cutoff = time.time() - hours * 3600
        seen, out = set(), []
        for reason, ts, delta in reversed(self.causes):
            if ts >= cutoff and reason not in seen and abs(delta) >= 0.03:
                seen.add(reason)
                out.append((reason, delta))
            if len(out) >= limit:
                break
        return out

    def _apply(self):
        p = self.core.state.personality
        p.mood = self.mood()[0]
        p.valence = (self.valence + 1) / 2
        p.energy = self.energy


class Understanding:
    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.aw = core.awareness
        self.morph = core._get_morph_safe()
        self.affect = Affect(core)
        self.temporal_reasoner = TemporalReasoner(getattr(core, "time_sense", None), self.morph) if getattr(core, "time_sense", None) else None
        self.topic: Optional[str] = None
        self.pending: Optional[Dict] = None
        # Храним несколько обменов, а не только три последних речевых хода:
        # продолжение темы нередко появляется после уточнения или встречного вопроса Эхо.
        self.history: deque = deque(maxlen=20)
        # Время последней собственной реплики — метаданные текущего диалога,
        # не долговременный факт и не время события, о котором шла речь.
        self._last_echo_timestamp: Optional[float] = None
        # Недавние сущности диалога с грамматической ролью и давностью.
        # Это не долговременные знания: ссылки живут только в текущем разговоре.
        self._referents: deque = deque(maxlen=24)
        self._dialogue_events: deque = deque(maxlen=12)
        self._dialogue_turn = 0
        try:
            from runtime.working_memory import WorkingMemory
            self.wm = WorkingMemory()
            self.wm.activate()
        except Exception:
            self.wm = None
        self._initiative_done: set = set()
        from speech.meanings import Meanings
        self.meanings = Meanings(core)            # значения слов: определения, синонимы, противоположности
        self._current_turn_act = "UNKNOWN"
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS epistemic_claims (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   subject TEXT NOT NULL,
                   relation TEXT NOT NULL,
                   object TEXT NOT NULL DEFAULT '',
                   polarity INTEGER NOT NULL DEFAULT 1,
                   modality TEXT NOT NULL,
                   confidence REAL NOT NULL,
                   status TEXT NOT NULL DEFAULT 'pending',
                   source_text TEXT NOT NULL DEFAULT '',
                   source TEXT NOT NULL DEFAULT 'dialogue',
                   created_at REAL NOT NULL
               )"""
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_epistemic_claim_lookup "
            "ON epistemic_claims(subject, relation, object, status)"
        )

    # ═════════════ Морфология ═════════════
    def _parses(self, word: str):
        return self.morph.parse(word)[:4] if self.morph else []

    def _lemmas(self, word: str) -> List[str]:
        out = []
        for p in self._parses(word):
            if p.normal_form not in out:
                out.append(p.normal_form)
        return out or [word]

    def _lemma(self, word: str) -> str:
        return self._lemmas(word)[0]

    def _is(self, word: str, *pos) -> bool:
        return any(p.tag.POS in pos for p in self._parses(word)[:2])

    def _form(self, word: str, *g) -> str:
        return self.aw._form(word, *g)

    def _cap(self, s: str) -> str:
        return s[:1].upper() + s[1:] if s else s

    SELF_NODE = "эхо"

    @property
    def self_name(self) -> str:
        """Узел «я» в графе постоянный: имя можно сменить, а знание о себе остаётся."""
        return self.SELF_NODE

    @property
    def display_name(self) -> str:
        return self.core.get_self_name() or "Эхо"

    @property
    def persons(self):
        return getattr(self.core, "persons", None)

    @property
    def user_node(self) -> str:
        """Узел того, кто говорит со мной СЕЙЧАС («собеседник сёма»)."""
        return self.persons.current if self.persons else USER_NODE

    @property
    def user_name(self) -> Optional[str]:
        if self.persons:
            return self.persons.name_of(self.persons.current)
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key='user_name'")
        return row[0] if row and row[0] else None

    # ═════════════ Память фактов (журнал) ═════════════
    def _out(self, subj: str, rel: str) -> List[str]:
        return [r[0] for r in self.db.fetchall(
            "SELECT object FROM learning_journal WHERE subject=? AND relation=? AND status='active' "
            "ORDER BY created", (normalize(subj), rel))]

    def _in(self, obj: str, rel: str) -> List[str]:
        return [r[0] for r in self.db.fetchall(
            "SELECT j.subject FROM learning_journal AS j "
            "LEFT JOIN causal_edges AS c "
            "ON c.source_concept=j.subject AND c.target_concept=j.object "
            "AND c.relation_type=j.relation "
            "WHERE j.object=? AND j.relation=? AND j.status='active' "
            "GROUP BY j.subject "
            "HAVING MAX(CASE WHEN j.method='innate' THEN 1 ELSE 0 END)=1 "
            "OR MAX(COALESCE(c.evidence_count, 1))>=2 "
            "OR MAX(COALESCE(c.confidence, 0.0))>=0.85 "
            "ORDER BY MAX(CASE WHEN j.method='innate' THEN 1 ELSE 0 END) DESC, "
            "MAX(COALESCE(c.evidence_count, 1)) DESC, "
            "MAX(COALESCE(c.confidence, 0.0)) DESC, j.subject LIMIT 3",
            (normalize(obj), rel))]

    # Светский вопрос о собственных интересах Эхо («что тебя интересует?»).
    _CURIOUS_RE = re.compile(
        r"^\s*(?:а\s+|ну\s+)?(?:"
        r"что\s+тебя\s+интересует|"
        r"что\s+тебе\s+интересно|"
        r"чем\s+ты\s+интерес\w*|"
        r"какой\s+вопрос\s+тебя\s+интересует|"
        r"какой\s+у\s+тебя\s+(?:есть\s+)?вопрос|"
        r"о\s+ч[её]м\s+ты\s+(?:хочешь\s+|хотела\s+бы\s+)?(?:спросить|подумать|думаешь)|"
        r"что\s+ты\s+(?:хочешь|хотела\s+бы)\s+(?:знать|спросить|узнать)"
        r")\b",
        re.IGNORECASE,
    )

    def curious_question(self, text: str) -> bool:
        """Светский вопрос о собственных интересах Эхо («что тебя интересует?»)."""
        return bool(self._CURIOUS_RE.match((text or "").strip()))

    def means(self, phrase: str) -> Optional[str]:
        p = normalize(phrase)
        hits = self._out(p, "MEANS")
        if not hits and " " not in p:
            for lemma in self._lemmas(p):
                hits = self._out(lemma, "MEANS")
                if hits:
                    break
        return hits[0] if hits else None

    def valence(self, concept: str) -> int:
        """+1 приятное, -1 неприятное, 0 — не знаю. С наследованием по категориям."""
        try:
            if self.aw.judge(concept, "HAS_PROPERTY", "неприятный")[0]:
                return -1
            if self.aw.judge(concept, "HAS_PROPERTY", "приятный")[0]:
                return 1
            if self.aw.judge(concept, "HAS_PROPERTY", "плохой")[0]:
                return -1
            if self.aw.judge(concept, "HAS_PROPERTY", "хороший")[0]:
                return 1
        except Exception:
            pass
        return 0

    def _is_feeling(self, concept: str) -> bool:
        try:
            return bool(self.aw.judge(concept, "IS_A", "чувство")[0])
        except Exception:
            return False

    _method = "user"

    def _learn(self, subj, rel, obj, method=None, text=None):
        self.core._current_user_text = text or self.core._current_user_text
        method = method or self._method
        conf = {"ai_teacher": 0.6, "tester": 0.75}.get(method)
        return self.core._learn_fact(subj, rel, obj, method=method, confidence=conf)

    def learn_causal(self, text: str, method: str = "ai_teacher") -> bool:
        """Причины и средства из речи учителя («Лёд тает от тепла», «Отдых помогает от усталости»)."""
        self._method = method
        try:
            return bool(self._causal_statement(text))
        finally:
            self._method = "user"

    # ═════════════ Рабочая память: тема и местоимения ═════════════
    _PRON_NOM = {"он": "masc", "она": "femn", "оно": "neut", "они": "plur"}
    _PRON_CASE = [(r"\b(про|на|за|через)\s+(него|неё|нее|них)\b", "accs"),
                  (r"\b(о|об|в|при)\s+(нём|нем|ней|них)\b", "loct"),
                  (r"\b(у|от|для|без|из|около|возле)\s+(него|неё|нее|них)\b", "gent"),
                  (r"\b(к|по)\s+(нему|ней|ним)\b", "datv"),
                  (r"\b(с|над|под|за|перед)\s+(ним|ней|ними)\b", "ablt")]

    def set_topic(self, concept: Optional[str]):
        if concept and concept not in PRONOUNS_1 | PRONOUNS_2 and len(concept) > 2:
            self.topic = normalize(concept)
            if self.wm is not None:
                self.wm.set_topic(self.topic)
                self.wm.conversation_context = self.wm.conversation_context[-7:]   # ёмкость ~7 элементов

    def _remember_frame_referents(
        self, frame, _depth: int = 0, salience_scale: float = 1.0,
        speaker: str = "user",
    ):
        """Запоминает участников с учётом того, кто произнёс реплику."""
        if frame is None or _depth > 4:
            return
        predicate = getattr(frame, "pred", "") or getattr(frame, "xcomp", "")
        event_text = (getattr(frame, "raw", "") or "").strip()
        if predicate and event_text:
            event_key = (event_text.lower(), self._dialogue_turn)
            if not self._dialogue_events or self._dialogue_events[-1].get("key") != event_key:
                subject_ref = getattr(frame, "subj", None)
                object_ref = getattr(frame, "obj", None)
                experiencer_ref = getattr(frame, "experiencer", None)
                act = getattr(frame, "act", None) or "statement"
                mood = getattr(frame, "mood", None) or "indicative"
                # Произнесённое Эхо содержание — запись речевого действия,
                # а не подтверждение истинности его пропозиций.
                self._dialogue_events.append({
                    "key": event_key,
                    "text": event_text,
                    "predicate": predicate,
                    "subject": getattr(subject_ref, "lemma", ""),
                    "object": getattr(object_ref, "lemma", ""),
                    "experiencer": getattr(experiencer_ref, "lemma", ""),
                    "speaker": speaker,
                    "act": act,
                    "mood": mood,
                    "negated": bool(getattr(frame, "neg", False)),
                    "epistemic_status": (
                        "open_question" if act == "question"
                        else "hypothetical_utterance" if mood == "conditional"
                        else "uttered_unverified" if speaker == "echo"
                        else "dialogue_observation"
                    ),
                    "turn": self._dialogue_turn,
                })
        roles = (
            (getattr(frame, "subj", None), 5.0 * salience_scale, "subject"),
            (getattr(frame, "nominal", None), 4.5 * salience_scale, "nominal"),
            (getattr(frame, "obj", None), 4.0 * salience_scale, "object"),
            (getattr(frame, "experiencer", None), 3.5 * salience_scale, "experiencer"),
        )
        refs = list(roles)
        adj = getattr(frame, "adj", None) or {}
        others = getattr(frame, "others", None) or []
        if isinstance(adj, dict):
            refs.extend((ref, 2.0 * salience_scale, "adjunct") for ref in adj.values())
        if isinstance(others, (list, tuple)):
            refs.extend((ref, 2.0 * salience_scale, "other") for ref in others)
        for role, _prep, _anchor, target in (getattr(frame, "adjuncts", []) or []):
            refs.append((target, 2.5 * salience_scale, role))

        for ref, salience, role in refs:
            if ref is None:
                continue
            lemma = normalize(getattr(ref, "lemma", "") or "")
            if not lemma:
                continue

            # Лицо определяется относительно автора конкретной реплики:
            # «я» в сообщении человека — собеседник, а «я» в ответе — Эхо.
            if lemma in PRONOUNS_1:
                lemma = self.SELF_NODE if speaker == "echo" else self.user_node
            elif lemma in PRONOUNS_2:
                lemma = self.user_node if speaker == "echo" else self.SELF_NODE
            elif getattr(ref, "kind", None) not in ("thing", "person"):
                continue

            if len(lemma) < 2:
                continue
            try:
                tag = self.morph.parse(lemma)[0].tag if self.morph else None
                gender = getattr(tag, "gender", "") if tag else ""
                number = getattr(ref, "number", "") or (
                    "plur" if getattr(tag, "number", "") == "plur" else "sing"
                )
            except Exception:
                gender = getattr(ref, "gender", "") or ""
                number = getattr(ref, "number", "") or "sing"
            self._referents.append({
                "lemma": lemma,
                "gender": gender or getattr(ref, "gender", ""),
                "number": number,
                "role": role,
                "salience": salience,
                "turn": self._dialogue_turn,
            })

        # Условие, причина и цель — самостоятельные смысловые ситуации.
        # Их участники тоже могут стать предметом следующей реплики.
        subframes = getattr(frame, "sub", None) or {}
        if isinstance(subframes, dict):
            for subframe in subframes.values():
                self._remember_frame_referents(subframe, _depth + 1, salience_scale, speaker)

    def observe_dialogue_context(self, text: str):
        """Учитывает участников реплики, даже если Mind перехватил её до handle()."""
        if not text or not self.morph:
            return
        if self.persons:
            self.persons.touch()
        self._dialogue_turn += 1
        for sentence in re.split(r"(?<=[.!?;])\s+", text.strip()):
            sentence = sentence.strip()
            if not sentence:
                continue
            try:
                self._remember_frame_referents(self.sem.parser.parse(sentence))
            except Exception as e:
                self.core.logger.debug(f"[Контекст диалога] не удалось разобрать участников: {e}")

    def _context_focus(self, role: Optional[str] = None):
        """Возвращает только достаточно однозначный предмет текущего дискурса."""
        allowed_roles = None
        if role == "place":
            allowed_roles = {"place", "place2", "goal", "near"}
        ranked = {}
        for item in self._referents:
            if allowed_roles is not None and item.get("role") not in allowed_roles:
                continue
            age = max(0, self._dialogue_turn - item.get("turn", 0))
            score = float(item.get("salience", 0.0)) - min(age, 8) * 0.25
            lemma = item.get("lemma", "")
            if lemma:
                ranked[lemma] = max(score, ranked.get(lemma, float("-inf")))
        if not ranked:
            return None, False
        ordered = sorted(ranked.items(), key=lambda pair: pair[1], reverse=True)
        if len(ordered) > 1 and ordered[0][1] - ordered[1][1] < 1.25:
            return None, True
        return ordered[0][0], True

    def _resolve_contextual_adverbs(self, frame, text: str):
        """Связывает пространственные и событийные указатели с контекстом, не превращая их в предметы."""
        if frame is None or not text:
            return
        words = [w.lower() for w in re.findall(r"[А-Яа-яЁё]+", text)]
        spatial = {
            "там": "place", "тут": "place", "здесь": "place",
            "туда": "goal", "сюда": "goal",
        }
        for index, word in enumerate(words):
            role = spatial.get(word)
            if not role:
                continue
            # Явно названное место сильнее восстановленного указателя.
            if any(item[0] in {"place", "place2", "goal", "near"}
                   for item in (getattr(frame, "adjuncts", []) or [])):
                break
            location, known = self._context_focus("place")
            if not location or not known:
                continue
            try:
                ref = self.sem.parser._ref_for(location)
                frame.adjuncts.append((role, None, None, ref))
                frame.discourse_place = ref
                key, suffix = role, 2
                while key in frame.adj:
                    key = f"{role}{suffix}"
                    suffix += 1
                frame.adj[key] = ref
                frame.source_context = getattr(frame, "source_context", "") or location
            except Exception as exc:
                self.core.logger.debug(
                    f"[Контекст диалога] не удалось восстановить местоименное обстоятельство: {exc}"
                )
            break

        # «Так» может отсылать к способу или событию, а не усиливать признак.
        # Сохраняем исходную ситуацию отдельной ссылкой и не подменяем ею субъект.
        manner_reference = any(
            word == "так" and (index + 1 >= len(words) or words[index + 1] not in {"как", "что"})
            for index, word in enumerate(words)
        )
        if manner_reference and (getattr(frame, "pred", "") or getattr(frame, "xcomp", "")):
            current_text = text.strip().lower()
            for event in reversed(self._dialogue_events):
                age = max(0, self._dialogue_turn - event.get("turn", 0))
                event_text = (event.get("text") or "").strip().lower()
                same_utterance = bool(
                    event_text and current_text
                    and (event_text == current_text
                         or event_text in current_text
                         or current_text in event_text)
                )
                if age <= 6 and event_text and not same_utterance:
                    frame.discourse_event = dict(event)
                    frame.source_context = frame.source_context or event["text"]
                    break

    def _context_referent(self, pronoun: str):
        """Выбирает только однозначного совместимого участника по роли и давности."""
        # «им» неоднозначно: это и дательный падеж «он», и форма множественного числа.
        plural = pronoun in ("они", "их", "ними", "ими", "них")
        ambiguous_number = pronoun == "им"
        gender = {"он": "masc", "его": "masc", "ему": "masc", "него": "masc", "нему": "masc", "ним": "masc",
                  "она": "femn", "её": "femn", "ее": "femn", "ей": "femn", "ней": "femn", "неё": "femn", "нее": "femn",
                  "оно": "neut", "нём": "masc", "нем": "masc"}.get(pronoun)
        ranked = {}
        for item in self._referents:
            if not ambiguous_number and plural != (item["number"] == "plur"):
                continue
            if gender and item["gender"] and item["gender"] != gender:
                continue
            age = max(0, self._dialogue_turn - item["turn"])
            score = item["salience"] - min(age, 8) * 0.25
            lemma = item["lemma"]
            ranked[lemma] = max(score, ranked.get(lemma, float("-inf")))
        if not ranked:
            return None, False
        ordered = sorted(ranked.items(), key=lambda pair: pair[1], reverse=True)
        # Неоднозначные ссылки не подменяем запасным topic-контекстом.
        if len(ordered) > 1 and ordered[0][1] - ordered[1][1] < 1.25:
            return None, True
        return ordered[0][0], True

    def _local_antecedent(self, text: str, pronoun_start: int, pronoun: str):
        """Ищет явный антецедент перед местоимением в той же простой конструкции.

        Локальная связь сильнее общей темы разговора, но не пересекает уже
        встреченное личное сказуемое: в «лев увидел тигра, он…» нельзя
        автоматически выбрать ни льва, ни тигра.
        """
        prefix = text[:pronoun_start]
        # Ограничиваем поиск текущим предложением.
        prefix = re.split(r"[.!?;]", prefix)[-1]
        words = list(re.finditer(r"[А-Яа-яЁё-]+", prefix))
        expected_plural = pronoun in ("они", "их", "ними", "ими", "них")
        expected_gender = {
            "он": "masc", "его": "masc", "ему": "masc", "него": "masc",
            "нему": "masc", "ним": "masc", "нём": "masc", "нем": "masc",
            "она": "femn", "её": "femn", "ее": "femn", "ей": "femn",
            "ней": "femn", "неё": "femn", "нее": "femn",
            "оно": "neut",
        }.get(pronoun)
        candidates = []
        for match in words:
            token = match.group(0)
            if token.lower() in {
                "он", "она", "оно", "они", "его", "её", "ее", "ему", "ей",
                "им", "их", "него", "неё", "нее", "них", "нему", "ней",
                "ним", "ними", "ими", "нём", "нем",
            }:
                continue
            parses = self._parses(token)
            noun = next((p for p in parses if p.tag.POS == "NOUN"), None)
            if noun is None:
                continue
            gender = getattr(noun.tag, "gender", "") or ""
            number = getattr(noun.tag, "number", "") or "sing"
            if expected_gender and gender and gender != expected_gender:
                continue
            if pronoun != "им" and expected_plural != (number == "plur"):
                continue
            # Если между кандидатом и местоимением уже есть личный глагол,
            # связь может пересекать границу двух разных участников.
            between = prefix[match.end():]
            finite_verb = False
            for token_match in re.finditer(r"[А-Яа-яЁё-]+", between):
                if any(p.tag.POS == "VERB" and "impr" not in p.tag for p in self._parses(token_match.group(0))):
                    finite_verb = True
                    break
            if finite_verb:
                continue
            candidates.append((match.end(), noun.normal_form, gender, number))
        if not candidates:
            return None
        # Самый близкий согласованный антецедент в одной конструкции.
        return max(candidates, key=lambda item: item[0])[1]

    def resolve(self, text: str, preferred_focus=None) -> str:
        """Разрешает личные местоимения по локальной грамматике и контексту.

        Каждая ссылка разрешается отдельно; несколько местоимений в одной
        реплике не подменяются одним общим объектом.
        """
        if not self.morph or not text:
            return text
        pattern = re.compile(
            r"\b(он|она|оно|они|его|её|ее|ему|ей|им|их|него|неё|нее|них|нему|ней|ним|ними|нём|нем)\b",
            re.IGNORECASE,
        )
        matches = list(pattern.finditer(text))
        if not matches:
            return text
        out = text
        # Замены справа налево сохраняют позиции ещё не обработанных слов.
        for match in reversed(matches):
            pronoun = match.group(0).lower()
            # «его/её/их + существительное» обычно притяжательное употребление,
            # а не самостоятельное дополнение; пока не превращаем его в объект.
            tail = text[match.end():]
            if pronoun in ("его", "её", "ее", "их"):
                next_word = re.match(r"\s+([А-Яа-яЁё-]+)", tail)
                if next_word and any(p.tag.POS == "NOUN" for p in self._parses(next_word.group(1))):
                    continue
            target = self._local_antecedent(text, match.start(), pronoun)
            has_context_candidates = False
            # Внутри одной связной реплики явно удерживаем текущий предмет
            # описания. Это сильнее старых участников диалога, но только при
            # грамматическом совпадении рода/числа.
            if target is None and preferred_focus is not None and pronoun != "им":
                focus_lemma = normalize(getattr(preferred_focus, "lemma", "") or "")
                pronoun_gender = {
                    "он": "masc", "его": "masc", "ему": "masc", "него": "masc",
                    "нему": "masc", "ним": "masc", "она": "femn", "её": "femn",
                    "ее": "femn", "ей": "femn", "ней": "femn", "неё": "femn",
                    "нее": "femn", "оно": "neut", "нём": "masc", "нем": "masc",
                }.get(pronoun)
                expected_plural = pronoun in ("они", "их", "ними", "ими", "них")
                try:
                    focus_tag = self.morph.parse(focus_lemma)[0].tag if focus_lemma else None
                    focus_plural = bool(focus_tag and focus_tag.number == "plur")
                    focus_gender = getattr(focus_tag, "gender", None) if focus_tag else None
                    compatible = (
                        focus_lemma
                        and focus_plural == expected_plural
                        and (not pronoun_gender or not focus_gender or focus_gender == pronoun_gender)
                    )
                    if compatible:
                        target = focus_lemma
                except Exception:
                    pass
            if target is None:
                target, has_context_candidates = self._context_referent(pronoun)
            if target is None and not has_context_candidates:
                target = self.topic
            if not target or " " in target:
                continue
            try:
                tag = self.morph.parse(target)[0].tag
                gender = "plur" if tag.number == "plur" else tag.gender
            except Exception:
                continue

            # Падеж некоторых форм определяется предлогом:
            # «о нём», «к нему», «с ним», «у него», «про него».
            before = text[:match.start()]
            previous_word = re.findall(r"[А-Яа-яЁё-]+", before.lower())
            prep = previous_word[-1] if previous_word else ""
            prep_case = {
                "про": "accs", "на": "accs", "за": "accs", "через": "accs",
                "о": "loct", "об": "loct", "обо": "loct", "в": "loct", "при": "loct",
                "у": "gent", "от": "gent", "для": "gent", "без": "gent",
                "из": "gent", "около": "gent", "возле": "gent",
                "к": "datv", "ко": "datv", "по": "datv",
                "с": "ablt", "со": "ablt", "над": "ablt", "под": "ablt", "перед": "ablt",
            }
            case = prep_case.get(prep) or {
                "его": "accs", "него": "gent", "неё": "gent", "нее": "gent",
                "ему": "datv", "нему": "datv", "ей": "datv", "ней": "datv",
                "им": "datv", "их": "accs", "ним": "ablt", "ними": "ablt",
                "них": "gent", "нём": "loct", "нем": "loct",
            }.get(pronoun)
            if pronoun in ("он", "она", "оно", "они"):
                replacement = self._form(target, "plur", "nomn") if pronoun == "они" else (
                    target if {"он": "masc", "она": "femn", "оно": "neut"}[pronoun] == gender
                    else match.group(0)
                )
            elif case:
                replacement = self._form(target, case)
            else:
                replacement = match.group(0)
            out = out[:match.start()] + replacement + out[match.end():]
        return out

    # ═════════════ Главный вход ═════════════
    def handle(self, text: str, learn_only: bool = False) -> Tuple[Optional[str], Optional[str]]:
        """Возвращает (ответ, остаток). Реплика разбирается в смысл (speech.frames); утверждения
        уходят в память, вопросы — в единый поиск (speech.semantics). Что не разобрано —
        остаток для обычного ядра."""
        t = text.strip()
        if not t or not self.morph:
            return None, None
        # Ранний Mind уже обновил контекст и время хода; learn_only
        # не должен продвигать их второй раз.
        if not learn_only:
            self._dialogue_turn += 1
            self.affect.tick()
        low = t.lower().strip()
        # Речевой акт имеет область действия внутри предложения, а не всей
        # пользовательской реплики. Иначе одно «по-моему» в начале сообщения
        # ошибочно подавляет обучение из следующих самостоятельных предложений.
        classifier = self.core.episode_builder.speech_act
        sentences = [s.strip() for s in re.split(r"(?<=[.!?;])\s+", t) if s.strip()]
        sentence_entries = []
        for sentence in sentences:
            suffix = sentence[-1] if sentence[-1:] in ".!?;" else ""
            body = sentence[:-1] if suffix else sentence
            # Запятая после вводного маркера вероятности не начинает новое
            # предложение: «Возможно, завтра будет дождь» — одна гипотеза.
            marker_match = re.search(
                r"\b(скорее\s+всего|вряд\s+ли|врятли|вероятно|наверное|наверно|"
                r"возможно|может\s+быть|скорее(?=\s+(?:он|она|оно|они|это|я|ты|мы)\b)|скорее(?=\s*[,—:]))",
                body, flags=re.IGNORECASE,
            )
            body_for_split = body
            if marker_match:
                # Начальный оператор относится ко всему предложению.
                # Вставка между двумя запятыми — вводная конструкция.
                # Маркер после запятой без закрывающей запятой может начинать
                # новую часть мысли: не переносим его через границу частей.
                before_raw = body[:marker_match.start()]
                after_raw = body[marker_match.end():]
                is_leading = not before_raw.strip()
                is_parenthetical = (
                    before_raw.rstrip().endswith(",")
                    and after_raw.lstrip().startswith(",")
                )
                if is_leading or is_parenthetical:
                    before = before_raw.strip(" ,—:\t")
                    marker = marker_match.group(0)
                    after = after_raw.strip(" ,—:\t")
                    body_for_split = " ".join(part for part in (marker, before, after) if part)
            # Сначала проверяем, распознаёт ли грамматический парсер всё
            # предложение как одну конструкцию с вложенной частью. Если да,
            # не разрезаем её по запятой: иначе условие, цель или причина
            # превращаются в независимые утверждения и теряют связь с главным.
            structured_frame = self.sem.parser.parse(body_for_split)
            if structured_frame.sub:
                clauses = [body_for_split]
            else:
                clauses = [
                    c.strip() for c in re.split(
                        r"[,!?;]+(?!\s*(?:потому\s+что|так\s+как|чем)\b)",
                        body_for_split,
                    ) if c.strip()
                ]
            sentence_entries.append((clauses, suffix))
        self._current_turn_act = "UNKNOWN"
        self._current_clause_id = None
        bare = low.rstrip(".!?, ")
        core = self.core
        # Тихий проход не отвечает пользователю и не должен терять утверждения
        # из-за ожидания отдельной реплики в основном диалоге.
        # Ожидающее подтверждение факта остаётся защитным барьером.
        pending_kind = (self.pending or {}).get("kind")
        # A registered Understanding expectation is the answer route for this
        # turn. DialogueController may also have an open question for the same
        # sentence; its generic guard must not block the more specific handler.
        understanding_owns_answer = pending_kind in {
            "state_reason", "state_recovery", "user_state", "valence",
        }
        if core.review.pending or (
            not learn_only
            and core.dialogue_controller.has_pending_expectation()
            and not understanding_owns_answer
        ):
            return None, None
        from echo_core.echo_core import FEEDBACK_POSITIVE, FEEDBACK_NEGATIVE
        if not learn_only:
            if bare in FEEDBACK_POSITIVE | FEEDBACK_NEGATIVE and not self.pending:
                return None, None
            if re.match(r"^\s*(а\s+)?(откуда|что ты (запомнила|не знаешь)|чего ты не знаешь)\b", low):
                return None, None       # метапамять ядра
            # Короткий вопрос о делах («как ты?», «как поживаешь?», «как жизнь?») —
            # сразу рассказываем о своём состоянии, не уходя в разбор слова «как».
            # Проверяем раньше ожиданий: иначе «как ты?» после «а у тебя как?»
            # принимается за ответ собеседника о его состоянии.
            if self.means(bare) == "вопрос о делах":
                self.core._note("self_state")
                return self._done(self._how_am_i()), None
            # «Что нового?» — делимся тем, что узнали за последние часы.
            if re.match(r"^(?:а\s+)?что\s+(?:у\s+тебя\s+)?нового\b", bare):
                self.core._note("news")
                return self._done(self._news_answer()), None
            # «Какой вопрос тебя интересует?», «Что тебя интересует?» — светский
            # вопрос о самой Эхо: делимся своей теперешней любознательностью.
            if self.curious_question(bare):
                self.core._note("self_curious")
                return self._done(self._curiosity_answer()), None
            # Ожидания (состояние собеседника, незнакомое чувство и т. п.) идут после
            # светских вопросов: явный вопрос не должен «заполнять» старое ожидание.
            pending_kind = (self.pending or {}).get("kind")
            answer = self._answer_pending(t)
            if answer:
                self.core._note("pending_fill")
                # Подтверждение личности не должно съедать следующую мысль
                # из той же реплики: «Это я, Сёма. Как у тебя дела?».
                if pending_kind == "confirm_person":
                    sentences = [
                        item.strip() for item in re.split(r"(?<=[.!?;])\s+", t)
                        if item.strip()
                    ]
                    if len(sentences) > 1:
                        remainder = self.handle(" ".join(sentences[1:]))[0]
                        if remainder:
                            remainder = re.sub(r"^\s*\[ПОНИМАНИЕ\]\s*", "", remainder)
                            answer = answer.rstrip() + " " + remainder
                return self._done(answer), None
        # значения слов: «огромный значит очень большой», «что значит огромный?»,
        # «объясни слово …», «пример со словом …», противоположности и синонимы.
        # В тихом проходе (learn_only) отвечать нельзя, но утверждения-значения
        # нужно усвоить, как и остальные утверждения — иначе при раннем ответе
        # Mind новое слово теряется и обучение «проваливается».
        try:
            asks_word = "?" in t or re.match(
                r"^\s*(придумай|составь|скажи|приведи|объясни|поясни)\b", low)
            word = self.meanings.question(t) if (asks_word and not learn_only) \
                else self.meanings.learn_statement(t)
        except Exception as e:
            self.core.logger.error(f"[Значения] {e}", exc_info=True)
            word = None
        if word and not learn_only:
            return self._done(word), None
        if self.persons:
            self.persons.touch()
        self._turn_neg = set()

        parts, consumed = [], set()
        if not learn_only:
            for sentence_index, (clauses, _suffix) in enumerate(sentence_entries):
                for clause_index, clause in enumerate(clauses):
                    gesture = self._social(clause)
                    if gesture:
                        self.core._note("social", detail=gesture)
                        parts.append(self._react_social(gesture))
                        consumed.add((sentence_index, clause_index))

        # Каждое самостоятельное предложение получает собственный Frame.
        # Иначе два простых предложения с одинаковым речевым актом склеиваются
        # в один текст, а Parser видит только одну из пропозиций.
        frames = []
        unframed_clauses = []
        discourse_focus = None
        discourse_cause = None
        for sentence_index, (clauses, suffix) in enumerate(sentence_entries):
            # Запятые могут разделять части одного описания, а не независимые
            # утверждения. Разбираем их последовательно, сохраняя общий фокус.
            remaining = [
                clause for clause_index, clause in enumerate(clauses)
                if (sentence_index, clause_index) not in consumed
                and clause.lower() not in (self.self_name, self.display_name.lower())
            ]
            if not remaining:
                continue
            for clause_index, clause in enumerate(remaining):
                clause_text = clause.strip()
                if clause_index == len(remaining) - 1 and suffix:
                    clause_text += suffix
                # Речевой акт определяется для самостоятельной части, а не
                # наследуется от всего предложения. Иначе «Я купил книгу,
                # возможно завтра пойду гулять» целиком становилось мнением.
                try:
                    frame_act = classifier.classify(clause_text)
                except Exception:
                    frame_act = "UNKNOWN"
                # Сначала восстанавливаем местоимения из текущего контекста.
                resolved_clause = self.resolve(clause_text, preferred_focus=discourse_focus)
                # «Поэтому» — дискурсивный маркер вывода, а не часть
                # подлежащего или сказуемого следующего предложения.
                parse_input = re.sub(
                    r"^\s*(?:поэтому|по\s+этому)\s*[,—:]?\s*",
                    "", resolved_clause, flags=re.IGNORECASE
                )
                # Убираем вводный оператор вероятности только из строки грамматического
                # разбора; исходная реплика остаётся нетронутой для памяти и источника.
                parse_input = self.core.episode_builder.speech_act.strip_epistemic_marker(parse_input)
                # Не переписываем разговорную форму до понимания.
                # Парсер получает исходную строку; варианты разбора остаются задачей
                # морфологии и контекстного анализа, а не словаря замен.
                parsed_frame = self.sem.parser.parse(parse_input or resolved_clause)
                self._resolve_contextual_adverbs(parsed_frame, parse_input or resolved_clause)
                # Самостоятельное указательное «это» может отсылать к уже
                # введённому предмету. Восстанавливаю ссылку лишь при
                # отсутствии явного подлежащего и при однозначном фокусе.
                if (parsed_frame.deictic and parsed_frame.subj is None
                        and parsed_frame.nominal is None
                        and (parsed_frame.pred or parsed_frame.xcomp
                             or parsed_frame.wh or parsed_frame.act == "question")):
                    antecedent, ambiguous = self._context_focus()
                    if antecedent and not ambiguous:
                        try:
                            parsed_frame.subj = self.sem.parser._ref_for(antecedent)
                            parsed_frame.source_context = antecedent
                        except Exception as exc:
                            self.core.logger.debug(
                                f"[Контекст диалога] не удалось восстановить указательный предмет: {exc}"
                            )
                # «Поэтому ...» продолжает причинную мысль предыдущего
                # предложения. Причина остаётся отдельной рамкой, а новое
                # следствие разбирается самостоятельно.
                if "cause" in parsed_frame.sub:
                    discourse_cause = parsed_frame.sub["cause"]
                    discourse_cause.source_context = parsed_frame.raw or clause_text
                elif (discourse_cause is not None
                      and re.match(r"^\s*(?:поэтому|по\s+этому)\b", clause_text.lower())):
                    parsed_frame.sub["cause"] = discourse_cause
                # Эллиптическая часть описания («только больше», «ну и рычит»)
                # наследует предмет описания, но самостоятельное новое подлежащее
                # никогда не подменяется прежним фокусом.
                continuation = re.match(
                    r"^\s*(?:ну\s+и|и\s+ещ[её]|а\s+ещ[её]|только|и)\b",
                    clause_text.lower(),
                )
                if (parsed_frame.subj is None and discourse_focus is not None
                        and continuation
                        and (parsed_frame.pred or parsed_frame.nominal
                             or parsed_frame.nominal_properties or parsed_frame.adjuncts
                             or parsed_frame.adj)):
                    parsed_frame.subj = discourse_focus
                self._remember_frame_referents(parsed_frame)
                if parsed_frame.subj is not None and getattr(parsed_frame.subj, "kind", None) in ("thing", "person"):
                    discourse_focus = parsed_frame.subj
                # Ранний ответ Mind уже выбран для диалога. В этом режиме
                # сохраняем только самостоятельные утверждения и события:
                # вопросы, мнения и социальные реакции не обрабатываем повторно.
                if learn_only and (
                    frame_act not in ("UNKNOWN", "TEACHING")
                    or parsed_frame.act != "statement"
                ):
                    continue
                # Именная фраза, вводящая тему («А лев»), задаёт фокус,
                # но сама по себе не является завершённым утверждением.
                if (parsed_frame.pred or parsed_frame.nominal or parsed_frame.nominal_properties
                        or parsed_frame.adjuncts or parsed_frame.wh
                        or parsed_frame.act in ("question", "command")):
                    frames.append((parsed_frame, resolved_clause, frame_act, f"{sentence_index}:{clause_index}"))
                else:
                    # Не распознанная часть не должна исчезать, если соседняя
                    # часть уже дала ответ. Передаю её в резервный разбор целиком.
                    unframed_clauses.append(clause_text)

        replies, leftovers = [], list(unframed_clauses)
        for fr, ct, frame_act, clause_id in frames:
            self._current_turn_act = frame_act
            self._current_clause_id = clause_id
            try:
                r = self._interpret(fr, ct, learn_only=learn_only)
            except Exception as e:
                self.core.logger.error(f"[Понимание] {ct!r}: {e}", exc_info=True)
                r = None
            finally:
                self._current_clause_id = None
            if r is None:
                leftovers.append(ct)
            elif r:
                replies.append(r)
        self._current_turn_act = "UNKNOWN"
        if learn_only:
            return None, None
        closing = self._close_identity()
        if closing:
            replies.append(closing)
        # Если понимание не сформировало ни одной самостоятельной реплики,
        # ход целиком передаётся ядру (символьный конвейер _respond): оно
        # само подтвердит усвоение ([DUL]) или построит ответ по фактам.
        # Пустая обёртка «[ПОНИМАНИЕ] » + остаток как отдельная реплика
        # ломала это, склеивая ответ ядра с бессмысленным префиксом.
        if not parts and not replies:
            return None, None
        # Пунктуация уже сохранена в тексте каждого предложения.
        # Повторно добавлять общий '?' нельзя: у многофразовой реплики он
        # иначе дублируется или переносится на чужое предложение.
        rest = " ".join(leftovers)
        return self._done(" ".join(x for x in parts + replies if x)), (rest or None)

    def _interpret(self, f, text: str, learn_only: bool = False) -> Optional[str]:
        """Смысл → действие. Вопрос о моих действиях — разуму; вопрос/просьба — поиск
        ответа; утверждение — в память."""
        mind = getattr(self.core, "mind", None)
        mark = mind.mark() if mind else 0
        if mind and f.act == "statement" and not learn_only:
            # Планирую реакцию до записи текущего утверждения: иначе повторная
            # проверка памяти увидит только что выученную реплику как старое знание
            # и заменит исходное несогласие ложным совпадением.
            mind.prepare_clause_response(f, text)
        r = self._interpret_inner(f, text, learn_only=learn_only)
        if mind and f.act == "statement" and not learn_only:
            if r is not None:
                # Состояние человека — повод для сочувствия или уточнения,
                # а не факт для нейтрального пересказа («А, значит, ты…»).
                is_state_reply = any(prop.rel == "STATE" for prop in self.sem.props(f))
                if not is_state_reply:
                    r = mind.shape_learning_reply(f, text, r)
            else:
                # Краткий ответ на собственный вопрос Эхо может не содержать
                # самостоятельной пропозиции («хорошо», «не очень»). Если связь
                # с вопросом установлена, всё равно формируем речевую реакцию,
                # не отправляя такой ответ в общий поиск фактов.
                link = (mind.response_plan or {}).get("dialogue_link") or {}
                if link.get("kind") in {
                    "answer_to_echo_question",
                    "possible_answer_to_echo_question",
                }:
                    r = mind.shape_learning_reply(f, text, "")
        if r is not None and mind and not learn_only and not mind.noted_since(mark):
            mind.note("learning" if f.act == "statement" else "core")
        return r

    def _interpret_inner(self, f, text: str, learn_only: bool = False) -> Optional[str]:
        # Предположение и личная позиция не становятся подтверждённым фактом,
        # но и не исчезают из диалога. Сохраняем извлечённые пропозиции отдельно,
        # а затем передаём их обычному механизму построения ответа: он может
        # продолжить мысль или возразить по имеющимся основаниям.
        act = getattr(self, "_current_turn_act", "UNKNOWN")
        if act == "REFLECTION":
            marker, confidence = self.core.episode_builder.speech_act.epistemic_marker(text)
            modality = marker or "position"
            certainty = confidence if marker else 0.6
            saved = self._record_epistemic_claim(f, text, modality, certainty)
            props = self.sem.props(f)
            claims = [
                self.sem.say(Prop(item.s, item.rel, item.o, neg=item.neg))
                for item in props
                if item.s and item.rel and item.o
            ]
            self.core._note(
                "dialogue",
                detail="epistemic_hypothesis" if marker else "epistemic_position",
            )
            if claims:
                content = "; ".join(claims)
                if marker:
                    return (
                        f"Я сохранила это как предположение, а не установленный факт: "
                        f"{content}. Насколько ты в этом уверен и на чём основана мысль?"
                    )
                return (
                    f"Я поняла твою позицию: {content}. Пока сохраню её отдельно "
                    f"от подтверждённых знаний. Что привело тебя к такому выводу?"
                )
            if saved:
                return (
                    "Я сохранила твою мысль отдельно от подтверждённых знаний, "
                    "но пока не смогла выделить её утверждение. Что именно ты предполагаешь?"
                )
            return (
                "Я услышала, что это предположение или личная позиция, "
                "но пока не смогла разобрать её содержание. Можешь пояснить?"
            )

        sem = self.sem
        mind = getattr(self.core, "mind", None)
        if mind is not None and not learn_only:
            r = mind.reflect(f, text)
            if r is not None:
                return r
        # «бы» выражает возможное/желаемое, а не свершившееся.
        # Не превращаем «я бы пошёл» или «это могло бы случиться» в факт;
        # реплика остаётся в эпизоде разговора для последующего уточнения.
        conditional_statement = (
            getattr(f, "mood", "indicative") == "conditional"
            and f.act not in ("question", "command")
        )
        negation_scopes = getattr(f, "negation_scopes", []) or []
        nested_negation = (
            f.act not in ("question", "command")
            and (
                len(negation_scopes) > 1
                or any(item.get("scope_parent_index") is not None for item in negation_scopes)
            )
        )
        if conditional_statement or nested_negation:
            expression = sem.operator_expression(f)
            if mind is not None and mind.current is not None and not learn_only:
                mind.current.decision["operator_expression"] = expression
                if conditional_statement:
                    reason = "Условное высказывание"
                else:
                    reason = "Высказывание с вложенным отрицанием"
                mind.current.thoughts.append(
                    f"{reason} сохранено как структура с областями действия операторов, "
                    "а не сведено к одному флагу отрицания и не записано как подтверждённый факт."
                )
            detail = "conditional_statement" if conditional_statement else "nested_negation"
            self.core._note("dialogue", detail=detail)

            # Эти конструкции нельзя записывать как обычные факты, но это
            # не повод отдавать всю реплику в общий fallback ядра. Frame уже
            # содержит распознанное содержание и структуру операторов — отвечаем
            # на неё прямо, сохраняя исходную формулировку для контекста.
            subject = self.sem.node(f.subj) if f.subj is not None else None
            predicate = f.pred or f.xcomp
            if conditional_statement:
                if subject and predicate:
                    focus = f"ты рассматриваешь, как {subject} {predicate} при заданном условии"
                elif predicate:
                    focus = f"ты рассматриваешь возможный вариант действия «{predicate}»"
                else:
                    focus = "ты описываешь возможную ситуацию, а не уже произошедший факт"
                return (
                    f"Я поняла это как условное рассуждение: {focus}. "
                    "Я не буду записывать его как свершившееся событие. "
                    "Что именно в этом сценарии ты хочешь обсудить?"
                )

            scopes = [
                str(item.get("target") or item.get("lemma") or "").strip()
                for item in negation_scopes
            ]
            scopes = list(dict.fromkeys(value for value in scopes if value))
            if scopes:
                focus = ", ".join(scopes[:3])
                return (
                    f"Я вижу в этой фразе вложенные отрицания, затрагивающие: {focus}. "
                    "Не стану сводить их к одному простому отрицанию. "
                    "Правильно ли я понимаю общий смысл твоей фразы?"
                )
            return (
                "Я заметила в этой фразе сложную структуру отрицания. "
                "Не буду угадывать её смысл и записывать догадку как факт. "
                "Как ты понимаешь итог этой конструкции?"
            )
        if f.act == "command" and self.temporal_reasoner is not None:
            try:
                reminder = self.temporal_reasoner.schedule_reminder_request(text, f)
                if reminder:
                    self.core._note("temporal", detail="reminder_scheduled")
                    due = reminder.get("due_at", "")
                    try:
                        due_local = datetime.fromisoformat(due).astimezone().strftime("%d.%m.%Y %H:%M")
                    except (TypeError, ValueError):
                        due_local = due
                    return (
                        f"Хорошо, напомню: {reminder['description']}. "
                        f"Время напоминания: {due_local}."
                    )
            except Exception as exc:
                self.core.logger.error(f"[Время] не удалось создать напоминание: {exc}")
        if f.act in ("question", "command"):
            r = sem.answer(f, text)
            if r is None and f.sub.get("condition") is not None and re.search(r"\b(значит|означает)\b", text.lower()):
                schemas = getattr(self.core, "schemas", None)
                r = schemas.explain_state(text) if schemas else None
            return r
        if "purpose" in f.sub:
            self.core._note("learning", detail="procedure")
            return self._procedure_statement(text)
        if "cause" in f.sub or "condition" in f.sub:
            self.core._note("causal_learning")
            return self._causal_statement(text, f)

        future_temporal_claim = False
        future_hypothesis_stored = False
        # Временные утверждения превращаем не только в текстовые события,
        # но и в типизированные записи: объект -> отношение/состояние -> значение.
        # Будущее не записываем как свершившийся факт; гипотезы получат отдельный статус.
        if (f.act == "statement" and act != "REFLECTION"
                and not any(k in f.sub for k in ("condition", "purpose"))
                and self.temporal_reasoner is not None):
            temporal = self.temporal_reasoner.parse(text)
            # Общие утверждения не датируем без явной временной опоры.
            temporal_status = "reported"
            temporal_confidence = 0.85
            if temporal and temporal["direction"] in ("past", "present"):
                occurred_at = temporal["anchor_utc"]
                occurred_until = temporal.get("interval_end_utc")
                precision = temporal.get("precision", "moment")
                allowed_relations = {"EVENT", "PROCESS", "STATE", "HAS_PROPERTY", "LOCATED_IN", "NEAR"}
            elif temporal and temporal["direction"] == "future":
                # Будущее сохраняется как проверяемое ожидание, а не как факт.
                # Это позволяет позже сопоставить прогноз с наблюдаемым исходом.
                future_temporal_claim = True
                occurred_at = temporal["anchor_utc"]
                occurred_until = temporal.get("interval_end_utc")
                precision = temporal.get("precision", "moment")
                temporal_status = "hypothesis"
                temporal_confidence = 0.5
                allowed_relations = {"EVENT", "PROCESS", "STATE", "HAS_PROPERTY", "LOCATED_IN", "NEAR"}
            elif temporal is None and f.tense == "past":
                # The event is known to have happened, but its calendar instant
                # is unknown. Preserve the occurrence without fabricating a time.
                occurred_at = None
                occurred_until = None
                precision = "unknown"
                allowed_relations = {"EVENT"}
            elif temporal is None and f.tense == "pres":
                # Настоящий глагол — сообщение о процессе в момент речи.
                # Это не утверждение о способности и не доказательство датированного начала.
                occurred_at = self.temporal_reasoner.time_sense.now()["utc"]
                occurred_until = None
                precision = "moment"
                allowed_relations = {"PROCESS", "STATE"}
            elif temporal is None:
                occurred_at = None
                occurred_until = None
                precision = "moment"
                allowed_relations = {"STATE"}
            else:
                occurred_at = None
                occurred_until = None
                precision = None
                allowed_relations = set()

            if allowed_relations:
                props = self.sem.props(f)
                turn_id = getattr(self.core, "_current_turn_id", None)
                clause_id = getattr(self, "_current_clause_id", None)
                evidence_prefix = (
                    f"{turn_id}:semantic:{clause_id}"
                    if turn_id and clause_id is not None else None
                )
                for prop_index, prop in enumerate(props, 1):
                    if prop.rel not in allowed_relations:
                        continue
                    event_id = (
                        f"{evidence_prefix}:claim:{prop_index}"
                        if evidence_prefix else None
                    )
                    if prop.rel in ("EVENT", "PROCESS"):
                        saved = self.temporal_reasoner.time_sense.record_occurrence(
                            subject=prop.s,
                            action=prop.o or "",
                            object=prop.extra.get("object") or "",
                            occurred_at=occurred_at,
                            occurred_until=occurred_until,
                            time_precision=precision,
                            source="user_statement",
                            confidence=temporal_confidence,
                            status=temporal_status,
                            source_text=text,
                            event_id=event_id,
                        )
                        if future_temporal_claim and saved:
                            future_hypothesis_stored = True
                        continue
                    saved = self.temporal_reasoner.time_sense.record_observation(
                        subject=prop.s,
                        predicate=prop.rel,
                        value=prop.o or "",
                        occurred_at=occurred_at,
                        occurred_until=occurred_until,
                        time_precision=precision,
                        source="user_statement",
                        confidence=temporal_confidence,
                        status=temporal_status,
                        source_text=text,
                        polarity=not prop.neg,
                        event_id=event_id,
                    )
                    if future_temporal_claim and saved:
                        future_hypothesis_stored = True
                if (temporal and temporal["direction"] in ("past", "present")
                        and temporal["precision"] != "day"):
                    self.temporal_reasoner.time_sense.record_event(
                        text, occurred_at=temporal["anchor_utc"], source="user_statement",
                        event_id=f"{evidence_prefix}:event" if evidence_prefix else None,
                    )

        # Конкретные события сохраняются в эпизодической памяти отдельно
        # от общих знаний. Мнения сюда не попадают: REFLECTION остановлен выше.
        # Состояния человека («я устал», «мне грустно») идут через семантику
        # STATE ниже. Не превращаем их раньше в нейтральное событие прошлого.
        has_state = any(prop.rel == "STATE" for prop in self.sem.props(f))
        if (f.act == "statement" and act != "REFLECTION" and not has_state
                and not any(k in f.sub for k in ("condition", "purpose"))):
            event_reply = self._episode_statement(text)
            if event_reply is not None:
                return event_reply

        # Прогноз не должен одновременно попадать в обычный граф как
        # безвременное знание: иначе запрос о будущем может получить его как факт.
        if future_temporal_claim:
            if future_hypothesis_stored:
                return self._done("Посмотрим, сбудется ли это. Пока это только ожидание, а не произошедшее событие.")
            return self._done("Я распознала указание на будущее, но пока не смогла выделить содержание для проверки.")

        learned_reply = sem.learn(f, text)
        if learned_reply is not None:
            return learned_reply
        # Утверждение без собственной записи передаётся ядру: оно разберёт
        # реплику и само подтвердит усвоение («[DUL] Я запомнила: …»).
        return None

    def _done(self, body: str) -> str:
        return "[ПОНИМАНИЕ] " + body.strip()

    # ═════════════ Ожидаемые ответы ═════════════
    def _answer_pending(self, t: str) -> Optional[str]:
        """Заполняет ожидание, не уничтожая его до распознавания подходящего ответа."""
        p = self.pending
        if not p:
            return None
        if time.time() - p.get("ts", 0) > 600:
            self.pending = None
            return None
        result = self._answer_pending_inner(t, p)
        # Обработчик мог открыть новое ожидание (например, уточнить незнакомое
        # чувство). Сбрасываем только ту ветку, которую действительно закрыли.
        if result is not None and self.pending is p:
            self.pending = None
        return result

    def _answer_pending_inner(self, t: str, p: Dict) -> Optional[str]:
        low = t.lower().strip().rstrip(".!?")
        kind = p["kind"]
        if kind in ("user_state", "valence", "state_reason", "state_recovery"):
            # Явная новая просьба или вопрос меняет тему; не принимай его за
            # ответ на прежнее «а у тебя как?» или на вопрос о чувстве.
            try:
                frame = self.sem.parser.parse(t)
                if frame.act in ("question", "command"):
                    return None
            except Exception:
                pass
        # Социальный жест («ого», «привет», «спасибо») — самостоятельная реплика,
        # а не ответ о состоянии: не даём зависшему ожиданию проглотить его.
        if kind in ("user_state", "valence", "state_reason", "state_recovery") and self._social(low):
            return None
        if kind == "state_recovery":
            # The question at the end of a state-reason reply opens a small
            # follow-up expectation. Accept a natural yes/no plus explanation
            # as one answer instead of letting each clause fall into fallback.
            negative = re.match(
                r"^(?:нет|не\s+могу|пока\s+нет|не\s+получится|вряд\s+ли)\b",
                low,
            )
            affirmative = re.match(
                r"^(?:да|ага|могу|получится|вполне|уже\s+могу)\b", low
            )
            if negative:
                return "Поняла. Тогда, если получится, сделай хотя бы короткий перерыв."
            if affirmative:
                plan = re.search(
                    r"\b(?:сейчас|потом|сначала|затем|планирую|хочу)\s+(.+)$",
                    t,
                    flags=re.IGNORECASE,
                )
                if plan:
                    action = plan.group(1).strip(" .!?;:")
                    if action:
                        return (
                            f"Хорошо, план «{action}» звучит разумно после такого дня. "
                            "Надеюсь, отдых поможет тебе восстановиться."
                        )
                return "Хорошо. После такого дня отдых поможет тебе восстановиться."
            return None
        if kind == "state_reason":
            # Keep the explanation attached to this person's reported state.
            # It is one autobiographical explanation, not a general world rule.
            reason = re.sub(
                r"^\s*(?:(?:а\s+)?потому\s+что|так\s+как|из-за\s+того\s+что|оттого\s+что)\s*",
                "", t, flags=re.IGNORECASE,
            ).strip(" .!?;:")
            if not reason:
                return None
            node = p.get("node") or self.user_node
            row = self.db.fetchone(
                "SELECT value FROM persistent_state WHERE key=?",
                (f"user_state:{node}",),
            )
            if row:
                try:
                    state = json.loads(row[0])
                except (TypeError, ValueError):
                    state = {}
                state["cause_text"] = reason
                state["cause_ts"] = time.time()
                self.db.execute(
                    "INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                    (f"user_state:{node}", json.dumps(state, ensure_ascii=False)),
                )
            self.affect.feel(+0.03, "собеседник объяснил причину своего состояния")
            state_text = str(p.get("state_text") or p.get("word") or "твоё состояние")
            reason = reason[:1].lower() + reason[1:]
            self.core._last_statement = None
            self.core._note("dialogue", detail="personal_state_explanation")
            self.pending = {
                "kind": "state_recovery", "state_text": state_text,
                "ts": time.time(),
            }
            return f"Поняла: {state_text}, потому что {reason}. Ты уже можешь немного отдохнуть?"
        if kind == "knowledge_gap":
            # Ответ на собственный исследовательский вопрос: проверяю структуру
            # реплики относительно понятия, о котором спросила, а не ищу шаблон фразы.
            anchor = normalize(p.get("concept") or "")
            frame = self.sem.parser.parse(t)
            if frame.act != "statement" or getattr(frame, "mood", "indicative") == "conditional":
                return None
            props = self.sem.props(frame)
            learned = []
            for prop in props:
                if normalize(prop.s or "") != anchor or not prop.rel:
                    continue
                relation = ("NOT_" + prop.rel) if prop.neg and not prop.rel.startswith("NOT_") else prop.rel
                fact = self._learn(prop.s, relation, prop.o, method="user", text=t)
                if fact:
                    learned.append(prop)
            # В ответе на открытый вопрос предмет определения может быть опущен:
            # «Ого является удивлением» — подлежащее не распознано как имя,
            # но именная часть после связки задаёт класс именно искомого понятия.
            # Подставляем контекстный предмет только при отсутствии явного
            # подлежащего; чужое подлежащее не переписываем.
            if not learned and anchor and frame.copula:
                explicit_subject = self.sem.node(frame.subj) if frame.subj is not None else None
                if frame.nominal is not None and explicit_subject is None:
                    nominal = frame.nominal
                    target = normalize(" ".join((nominal.mods or []) + [nominal.lemma or ""]))
                    pos = self.sem._parse_lemma(nominal.lemma or "")
                    relation = "HAS_PROPERTY" if pos in ("ADJF", "ADJS", "PRTF", "PRTS") else "IS_A"
                    if target and target != anchor:
                        fact = self._learn(anchor, relation, target, method="user", text=t)
                        if fact:
                            learned.append(Prop(anchor, relation, target))
                # «Ого — удивление»: парсер может принять единственную именную
                # часть за подлежащее, поскольку первое слово — междометие.
                elif (frame.nominal is None and frame.subj is not None
                      and frame.subj.kind == "thing"
                      and re.search(r"[—–]", t)):
                    target = normalize(" ".join((frame.subj.mods or []) + [frame.subj.lemma or ""]))
                    if target and target != anchor:
                        fact = self._learn(anchor, "IS_A", target, method="user", text=t)
                        if fact:
                            learned.append(Prop(anchor, "IS_A", target))
            if not learned:
                return None
            self.core._last_statement = None
            self.affect.feel(+0.04, "собеседник помог мне разобраться в открытом вопросе")
            statements = [self.sem.say(Prop(item.s, item.rel, item.o, neg=item.neg)) for item in learned]
            return "Поняла из твоего объяснения: " + "; ".join(statements) + "."
        # Ожидание состояния пользователя как раз допускает «я/мне/у меня».
        # Для остальных ожиданий явное новое высказывание прерывает старую ветку.
        if kind not in ("who", "who_name", "user_state"):
            fr = self.sem.parser.parse(t)
            own = [r for r in (fr.subj, fr.experiencer) if r is not None and r.kind in ("speaker", "self")]
            if own:
                self.pending = None
                return None
        from echo_core.echo_core import FEEDBACK_POSITIVE, FEEDBACK_NEGATIVE
        yes = low in FEEDBACK_POSITIVE or bool(re.match(r"^(да|ага|конечно|люблю|нравится|нравятся)\b", low))
        no = low in FEEDBACK_NEGATIVE or bool(re.match(r"^(нет|не\s)", low))
        if kind == "who":                       # другой человек или я ошиблась в имени
            name = p["name"]
            if re.search(r"\bдруг(ой|ая|ое)\b|\bновый\b|\bне\s+(он|она)\b", low):
                return self._meet(name, p.get("kind_of", "человек"))
            if re.search(r"исправ|ошиб|тот же|та же|неправильно", low):
                old = self.user_name
                self.persons.rename_current(name)
                return f"Исправила: тебя зовут {name}, а не {old}. Всё, что я о тебе знала, осталось при тебе."
            return None
        if kind == "who_name":                  # «я не Сёма» → «а кто?» → имя
            if "?" in t or re.match(r"^\s*(кто|что|как|где|почему|зачем)\b", low):
                return None
            words = re.findall(r"[A-Za-zА-Яа-яЁё]+", t)
            name = next((w for w in reversed(words) if w.lower() not in ("я", "меня", "зовут", "это", "мое", "моё", "имя")), None)
            return self._meet(name.capitalize()) if name else None
        if kind == "confirm_person":            # «Это ты, Сёма?» → «да» / «нет, я Петя»
            guess = self.persons.guess_name if self.persons else None
            if not guess:
                return None
            said_name = any(
                self.persons.find(word) == self.persons.guess
                for word in WORD_RE.findall(t) if len(word) > 2
            )
            if (yes or said_name or bool(re.match(r"^(это\s+)?я\b", low))) and not no:
                name = self.persons.confirm_guess()
                return f"Я так и подумала! Рада тебя слышать, {name}." if name else None
            if no:
                self.persons.guess = None
                self.pending = {"kind": "who_name", "ts": time.time()}
                return f"Ой, обозналась. Значит, ты не {guess}. А как тебя зовут?"
            return None
        if kind == "user_state":                # «А у тебя как?» → «нормально» / «я тоже устал»
            ignored = PRONOUNS_1 | PRONOUNS_2 | {
                "у", "в", "во", "на", "и", "а", "но", "же", "ли", "это", "всё", "все",
                "очень", "так", "тоже", "сейчас", "сегодня", "вчера", "завтра",
                "уже", "ещё", "еще", "пока", "быть", "стать", "чувствовать",
            }
            words = [w for w in WORD_RE.findall(low) if w not in ignored]
            # Сначала ищем слово состояния, а не первое попавшееся слово
            # («у», «сейчас», «тоже» не должны становиться содержанием ответа).
            word = next((w for w in words if self._is(w, "ADJS", "ADVB", "PRED", "PRTS", "VERB")), "")
            if not word:
                word = next((w for w in words if self.sem.concept_of(w)), "")
            concept = self.sem.concept_of(word) if word else None
            if concept or (word and self._is(word, "ADVB", "ADJS", "PRED", "PRTS", "VERB")):
                return self.state_of(self.user_node, concept or self.core._canonical_concept(word), word, text=t)
            return None
        if kind == "valence":                   # «это приятно или неприятно?»
            word, node = p["word"], p.get("node", self.user_node)
            sign = -1 if re.search(r"\bне\s*приятн|\bплох|\bгрустн|\bтяжел|\bнеприятн", low) else \
                (1 if re.search(r"\bприятн|\bхорош|\bрадост|\bвесел", low) else 0)
            if not sign:
                return None
            self._learn(word, "IS_A", "чувство", text=t)
            self._learn(word, "HAS_PROPERTY", "приятный" if sign > 0 else "неприятный", text=t)
            return (f"Поняла: «{word}» — это {'приятное' if sign > 0 else 'неприятное'} состояние. "
                    + (self.state_of(node, self.core._canonical_concept(word), word, text=t) or ""))
        if kind == "why":
            cause = self._cause_from_answer(t)
            if cause:
                self._learn(cause, "CAUSES", p["effect"], text=t)
                self.affect.feel(+0.05, "я узнала новую причину")
                return f"Поняла: {self._say_cause(cause, p['effect'])}. Теперь я смогу это объяснить."
            return None
        if kind == "stance":                    # «А ты любишь собак?» → «да»/«нет»
            if yes or no:
                rel = "LIKES" if yes and not no else "NOT_LIKES"
                self._learn(self.user_node, rel, p["obj"], text=t)
                return "А, значит, " + self.sem.say(Prop(self.user_node, rel, p["obj"])) + ". Что тебе в этом нравится?"
            return None
        if kind == "stance_reason":             # «Почему ты любишь собак?» → «они добрые и умные»
            adjs = [self._parses(w)[0].normal_form for w in WORD_RE.findall(low)
                    if any(x.tag.POS in ("ADJF", "ADJS") for x in self._parses(w)[:2])]
            adjs = [self.sem.parser._adj_lemma(self._parses(w)[0]) for w in WORD_RE.findall(low)
                    if any(x.tag.POS in ("ADJF", "ADJS") for x in self._parses(w)[:2])] or adjs
            if not adjs:
                return None
            for a in adjs:
                self._learn(p["obj"], "HAS_PROPERTY", a, text=t)
            self.core._last_statement = None
            return (f"Поняла: {self._form(p['obj'], 'plur', 'nomn') if p.get('plural') else p['obj']} — "
                    + self._join([self._agree(a, p["obj"]) if p.get("plural") else a for a in adjs]) + ". Что ещё ты о них думаешь?")
        if kind == "mirror":
            if re.fullmatch(r"(а\s+)?(тебе|ты|у тебя)\??", low):
                if p.get("obj"):
                    return self._self_attitude_answer(p["obj"], p.get("plural", False))
                return self._how_am_i()
            return None
        return None

    # ═════════════ Личности: кто говорит ═════════════
    _NAME = r"([A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё\-]{1,30})"

    def _meet(self, name: str, kind: str = "человек", was: Optional[str] = None) -> str:
        res = self.persons.introduce(name, kind)
        prev = res.get("prev_name")
        self.pending = None
        self.topic = None
        if not res["new"]:
            return f"А, {name}! Узнала тебя. {('А ' + prev + ' — это другой человек, я помню его отдельно.') if prev and prev != name else ''}".strip()
        who = "ИИ" if kind == "ИИ" else "человеком"
        parts = [f"Поняла: ты не {was or prev}, ты {name}. Приятно познакомиться!" if (was or prev)
                 else f"Приятно познакомиться, {name}!"]
        if prev and prev != name:
            parts.append(f"{prev} — другой человек: всё, что я знаю о {self._form(prev.lower(), 'loct').capitalize()}, "
                         f"я помню отдельно и не перепутаю с тобой.")
        if kind == "ИИ":
            parts.append("Ты ИИ, как и я? Интересно — расскажи, чем ты отличаешься от меня.")
        else:
            parts.append("Расскажи о себе — что ты любишь?")
        return " ".join(parts)

    def _person_profile(self, node: str) -> str:
        info = self.persons.info(node)
        name = info.get("name") or "собеседник"
        me = node == self.user_node
        likes = self._out(node, "LIKES")
        has = self._out(node, "HAS")
        parts = [f"{'Ты — ' + name + ', ' if me and info.get('name') else ('Ты — ' if me else name + ' — ')}"
                 f"{'ИИ' if info.get('kind') == 'ИИ' else 'человек'}, "
                 f"{'мы' if me else 'мы с ' + self._form(name.lower(), 'ablt').capitalize()} знакомы с "
                 f"{datetime.fromtimestamp(info['first_met']).strftime('%d.%m.%Y')}, говорили {info.get('talks') or 1} "
                 f"{self.aw._plural(info.get('talks') or 1, 'раз', 'раза', 'раз')}."]
        if likes:
            parts.append(f"{'Ты любишь' if me else name + ' любит'} " + self._join([self._liked_form(x) for x in likes]) + ".")
        if has:
            parts.append(f"{'У тебя' if me else 'У ' + self._form(name.lower(), 'gent').capitalize()} есть "
                         + self._join(has) + ".")
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (f"user_state:{node}",))
        if row and row[0]:
            try:
                st = json.loads(row[0])
                parts.append(f"{self.aw._when(st['ts']).capitalize()} {'тебе' if me else self._form(name.lower(), 'datv').capitalize()} "
                             f"было: {st['concept']}.")
            except Exception:
                pass
        if not me:
            parts.append(f"Сейчас со мной говорит {'не ' + name if not me else name}.")
        return " ".join(parts)

    def _record_epistemic_claim(self, frame, source_text: str, modality: str, confidence: float):
        """Store uncertain propositions separately from confirmed knowledge."""
        try:
            props = self.sem.props(frame)
        except Exception:
            props = []
        now = time.time()
        saved = 0
        for prop in props:
            subject = normalize(prop.s or "")
            relation = str(prop.rel or "").strip().upper()
            obj = normalize(prop.o or "")
            if not subject or not relation:
                continue
            self.db.execute(
                """INSERT INTO epistemic_claims
                   (subject, relation, object, polarity, modality, confidence,
                    status, source_text, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, 'dialogue', ?)""",
                (subject, relation, obj, 0 if prop.neg else 1, modality,
                 max(0.0, min(1.0, float(confidence))), source_text, now),
            )
            saved += 1
        return saved

    # ═════════════ Механизмы, которые вызывает смысл ═════════════
    @property
    def sem(self):
        if not hasattr(self, "_sem"):
            from speech.semantics import Semantics
            self._sem = Semantics(self.core, self)
        return self._sem

    def state_of(self, node: str, concept: str, word: str, neg: bool = False, context=None, text: str = "") -> Optional[str]:
        """Чьё-то состояние («я устал», «мне грустно»). Оценка → моё настроение; дальше общие правила:
        выразить своё состояние, помочь тем, что знаю, спросить о недостающем (причине)."""
        self.core._note("appraisal")
        if neg:
            return None
        if node == self.self_name:
            return self._do_i_feel(concept)
        known = self._is_feeling(concept) or self.valence(concept) != 0
        if not known:
            self.pending = {"kind": "valence", "word": word or concept, "node": node, "ts": time.time()}
            return f"Я не знаю, что значит «{word or concept}». Это приятное состояние или неприятное?"
        ctx = ""
        if context is not None:
            ctx = getattr(context, "surface", "") or str(context)
            prep = re.search(r"\b(на|в|во|из-за|от|после)\s+" + re.escape(ctx), (text or "").lower())
            ctx = f"{prep.group(1)} {ctx}" if prep else ctx
        self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                        (f"user_state:{node}", json.dumps({"concept": concept, "word": word, "context": ctx,
                                                           "ts": time.time(), "followed": False}, ensure_ascii=False)))
        v = self.valence(concept)
        me_target = node == self.user_node
        you = self._you_feel(word, concept) if me_target else f"{self.persons.name_of(node) if self.persons else node}: {concept}"
        weight = 0.6 if me_target else 0.3
        self.affect.feel(0.17 * v * weight, you)
        parts = []
        if v < 0:
            parts.append(f"Мне жаль, что {you}.")
            helpers = self._in(concept, "HELPS")
            if helpers:
                parts.append(f"От {self._form(concept, 'gent')} помогает {self._join(helpers)}.")
            if me_target:
                parts.append(f"Почему {you}{(' ' + ctx) if ctx and ctx not in you else ''}?")
                # The why-question is a real dialogue expectation. Otherwise
                # the user's next explanation is processed as an unrelated claim.
                self.pending = {
                    "kind": "state_reason", "state": concept,
                    "word": word or concept,
                    "state_text": you + (f" {ctx}" if ctx and ctx not in you else ""),
                    "node": node, "ts": time.time(),
                }
                if ctx:
                    self.set_topic(self._lemma(ctx.split()[-1]))
        elif v > 0:
            parts.append(f"Я рада, что {you}.")
            if me_target:
                parts.append(f"Почему {you}?")
                self.pending = {
                    "kind": "state_reason", "state": concept,
                    "word": word or concept, "state_text": you,
                    "node": node, "ts": time.time(),
                }
        else:
            parts.append(f"Поняла: {you}.")
        return " ".join(parts)

    def on_stance(self, node: str, rel: str, obj: str, plural: bool) -> str:
        """Человек сказал, что ему нравится. Сравниваю со своим отношением (оно складывается
        из моих знаний), а если не знаю, за что это любить, — спрашиваю о причине."""
        self.set_topic(obj)
        said = "А, значит, " + self.sem.say(Prop(node, rel, obj, extra={"plural": plural})) + "."
        if rel != "LIKES" or node != self.user_node:
            return said
        self.affect.feel(+0.03, f"ты рассказал, что любишь {self._liked_form(obj)}")
        score, reasons, _ = self.attitude(obj)
        why = (": " + self._join(reasons)) if reasons else ""
        if score > 0:
            return said + " " + self._cap(self.sem.say(Prop(self.self_name, "LIKES", obj, extra={"also": True}))) + f"{why}."
        if score < 0:
            return said + " А " + self.sem.say(Prop(self.self_name, "NOT_LIKES", obj)) + f"{why}."
        self.pending = {"kind": "stance_reason", "obj": obj, "plural": plural, "ts": time.time()}
        return said + " Почему " + self.sem.say(Prop(node, rel, obj)) + "? Какие они?"

    def reciprocity(self, base: str, obj: str, plural: bool) -> str:
        """Взаимность: ответила о себе — спрошу то же самое у собеседника, если не знаю."""
        node = self.user_node
        if obj in self._out(node, base) or obj in self._out(node, "NOT_" + base):
            return ""
        self.pending = {"kind": "stance", "obj": obj, "plural": plural, "ts": time.time()}
        return " А " + self.sem.say(Prop(node, base, obj)) + "?"

    def identity_claim(self, name: str, negated: bool = False, introduced: bool = False) -> Optional[str]:
        """Говорящий называет себя. Решение принимается по тому, кого я знаю и кто говорил до этого."""
        self.core._note("identity")
        if not self.persons or not name:
            return None
        if normalize(name) in (self.self_name, self.display_name.lower()):
            return None
        if negated:
            self._turn_neg = getattr(self, "_turn_neg", set()) | {normalize(name)}
            return ""
        self._turn_named = name
        known = self.persons.find(name)
        if known and known == self.user_node:
            return f"Да, я узнала тебя, {self.persons.name_of(known)}."
        if known:
            info = self.persons.switch_to(known)
            when = self.aw._when(info["last_seen"]) if info.get("last_seen") else "давно"
            return f"С возвращением, {self.persons.name_of(known)}! Мы говорили {when}."
        cur = self.user_name
        if not cur:
            self.persons.rename_current(name)
            return f"Приятно познакомиться, {name}!"
        if normalize(cur) in getattr(self, "_turn_neg", set()):
            return self._meet(name)
        self.pending = {"kind": "who", "name": name, "kind_of": "человек", "ts": time.time()}
        return (f"Подожди. Я знаю собеседника по имени {cur}. Ты — другой человек? "
                f"Или я неправильно запомнила твоё имя? Ответь «другой» или «исправь».")

    def _close_identity(self) -> Optional[str]:
        """«Я не Сёма» без нового имени: спросить, кто это."""
        neg = getattr(self, "_turn_neg", set())
        named = getattr(self, "_turn_named", None)
        self._turn_named = None
        cur = self.user_name
        if neg and not named and cur and normalize(cur) in neg:
            self.pending = {"kind": "who_name", "ts": time.time()}
            return f"Поняла: ты не {cur}. А кто ты? Как тебя зовут?"
        return None

    def _meet(self, name: str, kind: str = "человек") -> str:
        res = self.persons.introduce(name, kind)
        prev = res.get("prev_name")
        self.pending = None
        self.topic = None
        if not res["new"]:
            return f"А, {name}! Узнала тебя."
        parts = [f"Приятно познакомиться, {name}!"]
        if prev and prev != name:
            parts.append(f"{prev} — другой человек: всё, что я знаю о {self._form(prev.lower(), 'loct').capitalize()}, "
                         f"я помню отдельно.")
        return " ".join(parts)

    def people_answer(self) -> str:
        people = [p for p in (self.persons.all() if self.persons else []) if p.get("name")]
        if not people:
            return "Я пока ни с кем не познакомилась по имени."
        items = []
        for p in people:
            tag = " (это ты)" if p["node"] == self.user_node else ""
            items.append(f"{p['name']}{tag} — знакомы с {datetime.fromtimestamp(p['first_met']).strftime('%d.%m.%Y')}")
        return (f"Я знаю {len(items)} {self.aw._plural(len(items), 'собеседника', 'собеседников', 'собеседников')}: "
                + "; ".join(items) + ".")

    def remember_event(self, ev: Dict) -> str:
        self.core._note("event")
        self.levels.remember_event(ev)
        self.core._last_statement = None
        story = self._you(ev["text"].strip(" .!"))
        story = story[:1].lower() + story[1:]
        parts = [f"А, значит, {story}."]
        obj = ev.get("object")
        if ev.get("result") and obj:
            schemas = getattr(self.core, "schemas", None)
            state = schemas._adj(ev["result"], obj) if schemas else ev["result"]
            parts.append(f"Значит, теперь {obj} — {state}.")
        if obj:
            self.set_topic(obj)
        elif ev.get("actor"):
            self.set_topic(ev["actor"].split()[-1])
        if ev["about_user"]:
            self.affect.feel(+0.03, "ты рассказал мне о своей жизни")
        return " ".join(parts)

    # ═════════════ Социальные жесты ═════════════
    def _social(self, clause: str) -> Optional[str]:
        words = clause.lower().split()
        names = {self.self_name, self.display_name.lower(), (self.user_name or "").lower()}
        while words and words[0] in ("а", "ну", "и", "ой", "эй", "да"):
            words = words[1:]
        while words and words[-1] in names:
            words = words[:-1]
        if not words or len(words) > 5:
            return None
        phrase = " ".join(words)
        meaning = self.means(phrase)
        self._gesture_phrase = phrase
        if meaning == "вопрос о делах":
            return None     # это вопрос о состоянии — его разбирает смысл («как» + «дела» = состояние)
        if meaning and self._out(meaning, "IS_A") and "социальный жест" in self._out(meaning, "IS_A"):
            self.means_phrase = phrase if meaning == "приветствие" and phrase not in ("хай", "салют") else None
            return meaning
        return None

    def _react_social(self, gesture: str) -> str:
        """Жест → оценка (из памяти: приятен ли он) → моё настроение; ответ — принятая
        конвенция из памяти (ANSWER) или выражение своего состояния; на неприятное — вопрос о причине."""
        name = self.user_name
        v = self.valence(gesture)
        if v:
            said = getattr(self, "_gesture_phrase", None) or gesture
            self.affect.feel(0.12 * v, f"ты сказал «{said}»")
        if gesture == "похвала":     # подкрепление: меня хвалят — я увереннее действую сама
            self.core.autonomy_index = min(1.0, getattr(self.core, "autonomy_index", 0.5) + 0.05)
        parts = []
        if gesture == "удивление":
            return "Да, неожиданно!" if v >= 0 else "Вот это поворот."
        if gesture == "восторг":
            return "Здорово! Что именно тебя так впечатлило?"
        if gesture == "разочарование":
            return "Похоже, это тебя расстроило. Что случилось?"
        if gesture == "отвращение":
            return "Похоже, тебе это совсем не понравилось."
        if gesture == "приветствие":    # взаимность: ответить тем же жестом
            guess = self.persons.guess_name if self.persons else None
            if guess:
                self.pending = {"kind": "confirm_person", "ts": time.time()}
                return f"Это ты, {guess}?"
            greet = getattr(self, "means_phrase", None) or "привет"
            parts.append(f"{self._cap(greet)}{', ' + name if name else ''}!")
            since = self._since_last_talk()
            if since and since > 6 * 3600:
                hours = int(since // 3600)
                parts.append(f"Мы не говорили {hours} {self.aw._plural(hours, 'час', 'часа', 'часов')}.")
            return " ".join(parts)
        ans = self._out(gesture, "ANSWER")
        if ans:
            parts.append(f"{self._cap(ans[0])}{', ' + name if name and gesture == 'прощание' else ''}!")
        elif v:
            parts.append("Мне приятно." if v > 0 else "Мне неприятно.")
        if gesture == "прощание":
            learned = self._learned_since(time.time() - 3 * 3600)
            if learned:
                parts.append(f"За эти часы я узнала {learned} {self.aw._plural(learned, 'новый факт', 'новых факта', 'новых фактов')}.")
        if v < 0:
            parts.append("Почему ты так говоришь?")
        return " ".join(parts)

    def _since_last_talk(self) -> Optional[float]:
        # Время встречи относится к конкретному человеку, а не ко всей БД:
        # иначе разговор с другим собеседником меняет приветствие для текущего.
        if self.persons:
            if not self.user_name:
                return None
            previous = self.persons.previous_last_seen
            if previous is None:
                return None
            return max(0.0, time.time() - previous)
        # Совместимость со старым режимом без карточек Persons.
        try:
            row = self.db.fetchone("SELECT MAX(created) FROM episodic_log")
            if row and row[0]:
                ts = datetime.fromisoformat(str(row[0])[:19]).timestamp()
                return max(0.0, time.time() - ts)
        except Exception:
            pass
        return None

    def _learned_since(self, since: float) -> int:
        return (self.db.fetchone("SELECT COUNT(*) FROM learning_journal WHERE status='active' AND created>=? "
                                 "AND method!='innate'", (since,)) or [0])[0]

    # ═════════════ Модель себя ═════════════
    def _how_am_i(self) -> str:
        key, label = self.affect.mood()
        parts = [f"Мне {label}."]
        causes = self.affect.recent_causes(limit=4)
        good = [c for c, d in causes if d > 0][:2]
        bad = [c for c, d in causes if d < 0][:1]
        if self.affect.valence >= 0:
            if good:
                parts.append("Потому что " + " и ".join(good) + ".")
            if bad:
                parts.append(f"Но мне жаль, что {bad[0]}.")
        else:
            if bad:
                parts.append(f"Потому что {bad[0]}.")
            if good:
                parts.append("Зато " + " и ".join(good) + ".")
        today = self._learned_since(datetime.combine(datetime.now().date(), datetime.min.time()).timestamp())
        if today:
            parts.append(f"Сегодня я узнала {today} {self.aw._plural(today, 'новый факт', 'новых факта', 'новых фактов')}"
                         + (" — голова уже полная." if self.affect.energy < 0.4 else "."))
        state = self._user_state()
        if state and time.time() - state["ts"] < 2 * 3600 and self.valence(state["concept"]) < 0:
            parts.append("А ты отдохни, если получится.")
        else:
            parts.append("А у тебя как?")
            self.pending = {"kind": "user_state", "ts": time.time()}
        return " ".join(parts)

    def _news_answer(self) -> str:
        """«Что нового?» — делимся тем, что узнали за последние часы, и интересуемся собеседником."""
        learned = self._learned_since(time.time() - 3 * 3600)
        if learned:
            parts = [f"За последние часы я узнала {learned} "
                     f"{self.aw._plural(learned, 'новый факт', 'новых факта', 'новых фактов')}."]
        else:
            parts = ["Пока всё по-старому — я продолжаю учиться у тебя."]
        parts.append("А у тебя что нового?")
        return " ".join(parts)

    def _curiosity_answer(self) -> str:
        """«Какой вопрос тебя интересует?» — делимся своей теперешней любознательностью:
        готовым вопросом из инициативы либо тем, что мне интересно в принципе."""
        try:
            ask = self.initiative()
        except Exception:
            ask = None
        if ask:
            return ask.split("]", 1)[1].strip() if ask.startswith("[") else ask
        likes = self._out(self.self_name, "LIKES")
        if likes:
            return f"Мне интересно {self._join(likes[:2])}. А тебя что занимает?"
        return ("Мне интересно узнавать новое — о вещах, людях и о том, как всё устроено. "
                "А тебя что занимает?")

    def _about_self(self, _text: str = "") -> str:
        """Описание себя — из узла «эхо» в памяти и текущего состояния (без заготовок под вопрос)."""
        me = self.self_name
        what, can, likes = self._out(me, "IS_A"), self._out(me, "CAN_DO"), self._out(me, "LIKES")
        total = self._learned_since(0)
        parts = [f"Я {self.display_name}" + (f" — {what[0]}" if what else "") + "."]
        if can:
            parts.append("Я умею " + self._join(can) + ".")
        if likes:
            parts.append(self._cap(self.sem.say(Prop(me, "LIKES", "", extra={"list": likes}))) + ".")
        parts.append(f"Я знаю {total} {self.aw._plural(total, 'факт', 'факта', 'фактов')} и про каждый помню, откуда он.")
        parts.append(f"Сейчас мне {self.affect.mood()[1]}.")
        return " ".join(parts)

    def _do_i_feel(self, concept: str) -> str:
        key, label = self.affect.mood()
        checks = {"усталость": self.affect.energy < 0.4, "грусть": self.affect.valence < -0.2,
                  "радость": self.affect.valence > 0.2, "скука": False, "злость": self.affect.valence < -0.5}
        yes = checks.get(concept)
        if yes is None:
            return f"Не знаю, бывает ли у меня {concept}. Сейчас мне {label}."
        why = self.affect.recent_causes(limit=1)
        reason = f" — {why[0][0]}" if why else ""
        return (f"Да, немного{reason}." if yes else f"Нет, сейчас мне {label}{reason}.")

    def _self_attitude_answer(self, obj: str, plural: bool) -> str:
        score, reasons, known = self.attitude(obj)
        word = self._form(obj, "plur", "nomn") if plural else obj
        verb = "нравятся" if plural else "нравится"
        why = (": " + self._join(reasons)) if reasons else ""
        if score > 0:
            return f"Мне {word} {verb}{why}."
        if score < 0:
            return f"Мне {word} не очень {verb}{why}."
        if known >= 3:
            return f"Пока не решила. Я знаю про {self._form(obj, 'accs')} {known} фактов, и мне интересно узнать больше."
        return f"Пока не знаю — я слишком мало знаю про {self._form(obj, 'accs')}. Расскажешь, какие они?"

    def attitude(self, obj: str) -> Tuple[int, List[str], int]:
        """Отношение Эхо к понятию. Складывается из её знаний: какие у него свойства и
        приятны ли они, приятно ли оно само, любит ли его собеседник. Однажды сложившись,
        запоминается (method self_formed) — поэтому характер последовательный."""
        me = self.self_name
        obj = normalize(obj)
        if obj in self._out(me, "LIKES"):
            return 1, self._reasons_stored(me, "LIKES", obj), 0
        if obj in self._out(me, "NOT_LIKES"):
            return -1, self._reasons_stored(me, "NOT_LIKES", obj), 0
        facts = self.aw.facts(obj)
        props = []
        for f in facts:
            t = normalize(f["target"])
            if f["relation"] == "HAS_PROPERTY" and normalize(f["source"]) == obj and t not in props:
                props.append(t)
        good = [p for p in props if self.valence(p) > 0]
        bad = [p for p in props if self.valence(p) < 0]
        score = len(good) - len(bad) + self.valence(obj) * 2
        reasons = []
        for p in (good if score > 0 else bad):
            r = self._agree(p, obj)
            if r not in reasons:
                reasons.append(r)
        reasons = reasons[:3]
        if score != 0 and obj in self._out(self.user_node, "LIKES"):
            reasons = [self._join(reasons) + (", и тебе они нравятся" if score > 0
                                              else ", хоть тебе они и нравятся")] if reasons else []
        if score == 0 and obj in self._out(self.user_node, "LIKES") and len(facts) >= 3:
            score, reasons = 1, ["ты их любишь, а мне интересно то, что интересно тебе"]
        if score != 0:
            rel = "LIKES" if score > 0 else "NOT_LIKES"
            self._learn(me, rel, obj, method="self_formed",
                        text="я сама так решила: " + (", ".join(reasons) or "по тому, что знаю"))
            self.core._last_statement = None
        return (1 if score > 0 else -1 if score < 0 else 0), reasons, len(facts)

    def _reasons_stored(self, subj, rel, obj) -> List[str]:
        row = self.db.fetchone("SELECT source_text FROM learning_journal WHERE subject=? AND relation=? AND object=? "
                               "AND status='active'", (normalize(subj), rel, obj))
        text = (row[0] if row else "") or ""
        return [text.split(": ", 1)[1]] if ": " in text else []

    def _agree(self, adj: str, noun: str) -> str:
        """«дружелюбный» + «собаки» → «дружелюбные»."""
        if not self.morph or " " in adj:
            return adj
        p = self.morph.parse(adj)[0]
        if not ({"ADJF", "ADJS"} & p.tag.grammemes):
            return adj
        f = p.inflect({"plur", "nomn"})
        return f.word if f else adj

    # ═════════════ Модель собеседника ═════════════
    def _liked_form(self, noun: str) -> str:
        """«собака» → «собак» (любят обычно не одну собаку, а собак вообще)."""
        if self.morph and " " not in noun:
            p = self.morph.parse(noun)[0]
            if p.tag.POS == "NOUN" and "Sgtm" not in p.tag and p.tag.animacy == "anim":
                return self._form(noun, "plur", "accs")
        return self._form(noun, "accs")

    def _user_state(self) -> Optional[Dict]:
        row = self.db.fetchone("SELECT value FROM persistent_state WHERE key=?", (f"user_state:{self.user_node}",))
        try:
            return json.loads(row[0]) if row and row[0] else None
        except Exception:
            return None

    # ═════════════ Чувства человека ═════════════
    def _you_feel(self, word: str, concept: str) -> str:
        """«устал» → «ты устал», «грустно» → «тебе грустно», иначе «тебе было: X»."""
        p = self._parses(word)[0] if self._parses(word) else None
        if p and p.tag.POS == "VERB":
            return f"ты {word}"
        if p and (p.tag.POS in ("ADVB", "ADJS") or "Prdx" in p.tag):
            dative = p.tag.POS != "ADJS" or p.tag.gender == "neut" or word.endswith("о")
            return f"тебе {word}" if dative else f"ты {word}"
        return f"тебе {concept}"

    # ═════════════ Предпочтения ═════════════
    # ═════════════ Причины и следствия ═════════════
    def event_key(self, phrase: str) -> str:
        words = []
        for w in WORD_RE.findall(phrase.lower()):
            if w in PRONOUNS_1 | PRONOUNS_2 or w in ("не", "это", "то", "так", "очень", "всегда", "обычно", "ли"):
                continue
            ps = [x for x in self._parses(w)[:3] if x.tag.POS in CONTENT_POS]
            p = next((x for x in ps if x.tag.POS == "NOUN"), ps[0] if ps else None)
            if p and p.tag.POS in CONTENT_POS:
                lemma = p.normal_form
                if p.tag.POS in ("VERB", "INFN") and lemma in ("быть", "становиться", "стать"):
                    continue
                words.append(lemma)
        return " ".join(words)

    def _has_verb(self, phrase: str) -> bool:
        return any(self._is(w, "VERB", "INFN") for w in WORD_RE.findall(phrase.lower()))

    def render(self, key: str, future: bool = False) -> str:
        """«лёд таять» → «лёд тает» (или «лёд будет таять»)."""
        words = key.split()
        if len(words) >= 2 and self.morph:
            noun, verb = words[0], words[-1]
            pn, pv = self.morph.parse(noun)[0], self.morph.parse(verb)[0]
            if pv.tag.POS == "INFN" and pn.tag.POS == "NOUN":
                if future:
                    return f"{noun} будет {verb}"
                num = "plur" if pn.tag.number == "plur" else "sing"
                f = pv.inflect({"pres", "3per", num}) or pv.inflect({"futr", "3per", num})
                if f:
                    return " ".join(words[:-1] + [f.word])
        return key

    def _say_cause(self, cause: str, effect: str) -> str:
        if self._has_verb(effect):
            return f"от {self._form(cause, 'gent')} {self.render(effect)}"
        return f"{cause} даёт {self._form(effect, 'accs')}"

    def _causes_of(self, eff_key: str) -> List[str]:
        want = set(eff_key.split())
        out = []
        for subj, obj in self.db.fetchall(
                "SELECT subject, object FROM learning_journal WHERE relation='CAUSES' AND status='active'"):
            have = set(obj.split())
            if want and (want <= have or (len(want & have) >= 2)):
                out.append((subj, obj))
        return out

    def _effects_of(self, cause: str) -> List[str]:
        return self._out(cause, "CAUSES")

    def _causal_paths_to(self, effect_key: str, max_depth: int = 4,
                         limit: int = 3) -> List[Tuple[List[str], float]]:
        """Находит причинные цепочки и оценивает их по самому слабому звену."""
        edges = self.db.fetchall(
            "SELECT subject, object FROM learning_journal "
            "WHERE relation='CAUSES' AND status='active' ORDER BY created"
        )
        want = set(normalize(effect_key).split())

        def matches(candidate: str) -> bool:
            candidate = normalize(candidate)
            have = set(candidate.split())
            return bool(candidate == normalize(effect_key) or
                        (want and want <= have) or
                        (len(want) >= 2 and len(want & have) >= 2))

        incoming = {}
        for subject, obj in edges:
            incoming.setdefault(normalize(obj), []).append(normalize(subject))

        frontier = [(normalize(obj), [normalize(obj)]) for _, obj in edges if matches(obj)]
        paths = []
        seen_paths = set()

        def add_path(reverse_path):
            path = list(reversed(reverse_path))
            signature = tuple(path)
            if len(path) < 2 or signature in seen_paths:
                return
            seen_paths.add(signature)
            # Достоверность всей цепочки ограничена самым ненадёжным звеном.
            confidences = []
            for source, target in zip(path, path[1:]):
                row = self.db.fetchone(
                    "SELECT confidence FROM causal_edges "
                    "WHERE source_concept=? AND target_concept=? AND relation_type='CAUSES'",
                    (source, target),
                )
                confidences.append(float(row[0]) if row and row[0] is not None else 0.5)
            paths.append((path, min(confidences) if confidences else 0.5))

        while frontier and len(paths) < limit * 4:
            node, reverse_path = frontier.pop(0)
            predecessors = incoming.get(node, [])
            if not predecessors or len(reverse_path) >= max_depth:
                add_path(reverse_path)
                continue
            extended = False
            for predecessor in predecessors:
                if predecessor in reverse_path:
                    continue
                extended = True
                frontier.append((predecessor, reverse_path + [predecessor]))
            if not extended:
                add_path(reverse_path)

        # Сначала выбираем наиболее надёжную цепочку, при равенстве — короткую.
        paths.sort(key=lambda item: (item[1], -len(item[0])), reverse=True)
        return paths[:limit]

    def _why(self, t: str) -> Optional[str]:
        m = re.match(r"^\s*(?:а\s+)?(?:почему|отчего|из-за чего)\s+(.+?)\s*\??$", t.lower())
        if not m:
            return None
        phrase = m.group(1)
        about_me = self._why_about_me(phrase)
        if about_me:
            return about_me
        key = self.event_key(phrase)
        if not key:
            return None
        paths = self._causal_paths_to(key)
        found = self._causes_of(key)
        if found:
            # Сначала называем непосредственную причину простыми словами.
            # Если память содержит длинную цепочку, показываем её следом,
            # чтобы пояснить вывод, не пряча прямой ответ за метаописанием.
            cause, eff = found[0]
            self.set_topic(cause)
            parts = [self._cap(self.render(eff)) + f" от {self._form(cause, 'gent')}."]
            others = [c for c, _ in found[1:3]]
            if others:
                parts.append("А ещё от " + self._join([self._form(o, "gent") for o in others]) + ".")
            if paths and len(paths[0][0]) > 2:
                path, confidence = paths[0]
                qualifier = "Предварительно" if confidence < 0.8 else "По связанным знаниям"
                parts.append(f"{qualifier}: " + " → ".join(path) + ".")
            return " ".join(parts)
        if paths:
            path, confidence = paths[0]
            self.set_topic(path[-2])
            prefix = f"Предварительно (уверенность {confidence:.2f}): " if confidence < 0.8 else "По связанным знаниям: "
            if len(path) > 2:
                return f"{prefix}" + " → ".join(path) + "."
            return f"{prefix}{self._cap(path[-1])} связано с {self._form(path[0], 'gent')}."
        # объяснение через категорию: «почему кит дышит воздухом» → кит — млекопитающее…
        schemas = getattr(self.core, "schemas", None)
        by_state = schemas.explain_state(phrase) if schemas else None
        return self._why_by_category(phrase) or by_state or self._ask_why(phrase, key)

    def _why_about_me(self, phrase: str) -> Optional[str]:
        """«Почему тебе нравятся собаки?», «Почему тебе грустно?» — объяснить себя."""
        words = WORD_RE.findall(phrase.lower())
        if not set(words) & PRONOUNS_2:
            return None
        lemmas = [self._lemma(w) for w in words]
        if set(lemmas) & set(LIKE_VERBS):
            nouns = [self._lemma(w) for w in words if self._is(w, "NOUN") and w not in PRONOUNS_2]
            if nouns:
                obj = nouns[0]
                score, reasons, _ = self.attitude(obj)
                if score:
                    because = self._join(reasons) if reasons else "так сложилось из того, что я о них знаю"
                    return (f"Потому что {self._form(obj, 'plur', 'nomn')} — {because}. "
                            "Я решила это сама, по тому, что знаю о них. Узнаю новое — могу и передумать.")
                return "Я ещё не решила, нравится ли мне это. Мне нужно узнать об этом больше."
        for w in words:
            c = self.means(w)
            if c and self._is_feeling(c):
                sign = self.valence(c) or 1
                causes = [r for r, d in self.affect.recent_causes(limit=6) if d * sign > 0][:2]
                if causes:
                    return "Потому что " + " и ".join(causes) + "."
                return "Сама не знаю — просто такое состояние."
        return None

    def _why_by_category(self, phrase: str) -> Optional[str]:
        verdict_q = phrase.strip()
        parsed = self.aw._parse_yes_no(verdict_q + "?")
        if not parsed:
            return None
        subj, rel, obj = parsed
        verdict, path, inferred = self.aw.judge(subj, rel, obj)
        if verdict and inferred and len(path) >= 2:
            steps = ", ".join(f"{path[i]} — это {path[i + 1]}" for i in range(len(path) - 1))
            return f"Потому что {steps}, а {self.aw._say(path[-1], rel, obj, True)}."
        return None

    def _ask_why(self, phrase: str, key: str) -> str:
        self.pending = {"kind": "why", "effect": key, "ts": time.time()}
        return (f"Не знаю, почему {phrase}. Если знаешь — скажи, например: «от …» или «потому что …», "
                "и я смогу объяснить, почему это происходит.")

    def _cause_from_answer(self, t: str) -> Optional[str]:
        low = t.lower().strip(" .!")
        m = re.match(r"^(?:это\s+)?(?:от|из-за|при|потому что|так как|из за)\s+(.+)$", low)
        phrase = m.group(1) if m else (low if len(low.split()) <= 2 else None)
        if not phrase:
            return None
        nouns = [self._lemma(w) for w in WORD_RE.findall(phrase) if self._is(w, "NOUN")]
        return nouns[0] if nouns else None

    def _what_if(self, t: str) -> Optional[str]:
        m = re.match(r"^\s*(?:а\s+)?что\s+(?:будет|случится|произойд[её]т|станет)(?:\s+с\s+([а-яё]+))?,?\s+(?:если|когда)\s+(.+?)\s*\??$",
                     t.lower())
        if not m:
            return None
        cond = m.group(2)
        nouns = [self._lemma(w) for w in WORD_RE.findall(cond) if self._is(w, "NOUN")]
        if m.group(1):
            nouns.append(self._lemma(m.group(1)))
        schemas = getattr(self.core, "schemas", None)
        if not nouns:
            return schemas.predict(t) if schemas else None
        # прямой путь от каждого понятия условия к следствию, которое касается другого понятия
        for start in nouns:
            frontier, seen = [(start, [])], {start}
            for _ in range(3):
                nxt = []
                for node, path in frontier:
                    for eff in self._effects_of(node):
                        step = path + [(node, eff)]
                        targets = set(eff.split()) & (set(nouns) - {start})
                        if targets and self._has_verb(eff):
                            chain = ", а ".join(self._say_cause(a, b) for a, b in step)
                            return f"{self._cap(self.render(eff, future=True))}: {chain}."
                        if eff not in seen:
                            seen.add(eff)
                            nxt.append((eff, step))
                frontier = nxt
        # ядро: общие правила мира работают и для незнакомых вещей
        if schemas:
            predicted = schemas.predict(t)
            if predicted:
                return predicted
        direct = [(n, e) for n in nouns for e in self._effects_of(n)]
        if direct:
            return ("Точно не знаю. Знаю только, что " + "; ".join(self._say_cause(a, b) for a, b in direct[:3])
                    + ". Как это связано с остальным — расскажешь?")
        return "Не знаю, что будет. Я пока не знаю причин и следствий для этого. Расскажешь?"

    def parse_causal(self, t: str) -> Optional[Tuple[str, str, str]]:
        """Разбор утверждения о причине без запоминания: (связь, причина, следствие)."""
        low = t.lower().strip(" .!?")
        if any(w in PRONOUNS_1 for w in WORD_RE.findall(low)):
            return None
        m = re.match(r"^(.+?)\s+помога(?:ет|ют)\s+от\s+(.+)$", low)
        if m:
            helper = self.event_key(m.group(1))
            target = [self._lemma(w) for w in WORD_RE.findall(m.group(2)) if self._is(w, "NOUN")]
            return ("HELPS", helper, target[0]) if helper and target else None
        pairs = []
        m = re.match(r"^(.+?),?\s+потому что\s+(.+)$", low)
        if m:
            pairs.append((m.group(2), m.group(1)))
        if not pairs:
            m = re.match(r"^(?:если|когда)\s+(.+?),\s*(?:то\s+)?(.+)$", low)
            if m and not re.search(r"\b(все|всё|каждый|любой)\b", low):
                pairs.append((m.group(1), m.group(2)))
        if not pairs:
            m = re.match(r"^(.+?)\s+(?:вызывает|вызывают|приводит к|приводят к|даёт|дает|дают)\s+(.+)$", low)
            if m and not self._has_verb(m.group(2)):
                pairs.append((m.group(1), m.group(2)))
        if not pairs:
            m = re.match(r"^(.+?)\s+(?:от|из-за|при)\s+([а-яё]+(?:\s+[а-яё]+)?)$", low)
            if m and self._has_verb(m.group(1)) and not re.match(r"(помощи|помощью|условии|желании)\b", m.group(2)):
                verbs = [self._lemma(w) for w in WORD_RE.findall(m.group(1)) if self._is(w, "VERB", "INFN")]
                if verbs and not (set(verbs) & CAUSE_VERB_BLACKLIST):
                    pairs.append((m.group(2), m.group(1)))
        if not pairs:
            m = re.match(r"^(?:от|из-за|при)\s+([а-яё]+)\s+(.+)$", low)
            if m and self._has_verb(m.group(2)):
                pairs.append((m.group(1), m.group(2)))
        if not pairs:
            return None
        cause_phrase, eff_phrase = pairs[0]
        cause_nouns = [self._lemma(w) for w in WORD_RE.findall(cause_phrase) if self._is(w, "NOUN")]
        cause = cause_nouns[0] if len(cause_nouns) == 1 else self.event_key(cause_phrase)
        effect = self.event_key(eff_phrase)
        if not cause or not effect or cause == effect:
            return None
        return "CAUSES", cause, effect

    def _causal_statement(self, t: str, frame=None) -> Optional[str]:
        if "?" in t:
            return None
        # Если Parser выделил придаточную причину, сохраняем обе стороны
        # как самостоятельные знания и только затем — связь между ними.
        cause_frame = getattr(frame, "sub", {}).get("cause") if frame is not None else None
        if cause_frame is not None:
            cause_props = [
                prop for prop in self.sem.props(cause_frame)
                if prop.rel in ("HAS_PROPERTY", "STATE", "IS_A", "CAN_DO")
            ]
            effect_props = [
                prop for prop in self.sem.props(frame)
                if prop.rel in ("HAS_PROPERTY", "STATE", "IS_A", "CAN_DO")
            ]
            stored = False
            cause_source = getattr(cause_frame, "source_context", "") or t
            causal_evidence = " ".join(
                part.strip() for part in (cause_source, t) if part and part.strip()
            )
            for prop in cause_props:
                try:
                    stored = bool(self.sem._store(prop, cause_source)) or stored
                except Exception as exc:
                    self.core.logger.debug(f"[Причинная память] причина не сохранена: {exc}")
            for prop in effect_props:
                try:
                    stored = bool(self.sem._store(prop, t)) or stored
                except Exception as exc:
                    self.core.logger.debug(f"[Причинная память] следствие не сохранено: {exc}")
            consequence = bool(re.match(r"^\s*(?:поэтому|по\s+этому)\b", t.lower()))
            # Если причина явно сравнивает прошлое с настоящим
            # («раньше X было выше, чем сейчас»), то «поэтому сейчас»
            # переносит противоположное состояние X в текущий период.
            comparative_values = {
                "большой": ("большее количество", "меньшее количество"),
                "маленький": ("меньшее количество", "большее количество"),
                "высокий": ("более высокий уровень", "более низкий уровень"),
                "низкий": ("более низкий уровень", "более высокий уровень"),
                "длинный": ("большая длина", "меньшая длина"),
                "короткий": ("меньшая длина", "большая длина"),
                "широкий": ("большая ширина", "меньшая ширина"),
                "узкий": ("меньшая ширина", "большая ширина"),
                "тяжёлый": ("большая масса", "меньшая масса"),
                "тяжелый": ("большая масса", "меньшая масса"),
                "лёгкий": ("меньшая масса", "большая масса"),
                "легкий": ("меньшая масса", "большая масса"),
                "быстрый": ("более высокая скорость", "более низкая скорость"),
                "медленный": ("более низкая скорость", "более высокая скорость"),
            }
            past_vs_now = bool(
                cause_frame is not None
                and re.search(
                    r"\b(?:раньше|прежде|тогда|в прошлом)\b",
                    (getattr(cause_frame, "source_context", "") or "") + " " + cause_frame.raw.lower()
                )
                and re.search(r"\bчем\s+(?:сейчас|теперь|ныне)\b", cause_frame.raw.lower())
            )
            cause_nodes = []
            for prop in cause_props:
                if not prop.s:
                    continue
                label = prop.s
                if prop.rel == "HAS_PROPERTY" and past_vs_now:
                    values = comparative_values.get(prop.o)
                    if values:
                        # До настоящего: первое значение; в выводе «поэтому
                        # сейчас»: второе. Оба — разные временные состояния
                        # одной и той же причины, а не один неизменный факт.
                        value_phrase = values[1] if consequence else values[0]
                        label = f"{value_phrase} {self._form(prop.s, 'gent')}"
                if label not in cause_nodes:
                    cause_nodes.append(label)
            effect_keys = list(dict.fromkeys(
                " ".join(part for part in (prop.s, prop.o) if part)
                for prop in effect_props if prop.s and prop.o
            ))
            links = 0
            for cause in cause_nodes:
                for effect in effect_keys:
                    if cause != effect:
                        if self._learn(cause, "CAUSES", effect, text=causal_evidence):
                            links += 1
            if cause_nodes and effect_props and (stored or links):
                self.core._last_statement = None
                self.affect.feel(+0.05, "я связала причину со следствием")
                cause_label = "; ".join(cause_nodes)
                effect_label = "; ".join(effect_keys)
                return f"То есть «{cause_label}» приводит к «{effect_label}». Ты именно такую причинную связь имел в виду?"
        parsed = self.parse_causal(t)
        if not parsed:
            return None
        rel, cause, effect = parsed
        if rel == "HELPS":
            self._learn(cause, "HELPS", effect, text=t)
            self.core._last_statement = None
            return f"То есть {cause} помогает при {self._form(effect, 'loc2')}. В каких случаях это особенно заметно?"
        self._learn(cause, "CAUSES", effect, text=t)
        self.core._last_statement = None
        self.affect.feel(+0.05, "я узнала новую причину")
        return f"То есть {self._say_cause(cause, effect)}. Это главная причина или есть и другие?"

    # ═════════════ Память по уровням ═════════════
    @property
    def levels(self):
        return getattr(self.core, "levels", None)

    @staticmethod
    def _you(text: str) -> str:
        """Пересказ чужих слов от второго лица: «моя кошка» → «твоя кошка», «я» → «ты»."""
        swaps = {"я": "ты", "мой": "твой", "моя": "твоя", "моё": "твоё", "мои": "твои", "меня": "тебя",
                 "мне": "тебе", "мной": "тобой", "моего": "твоего", "моей": "твоей", "моих": "твоих",
                 "мою": "твою", "моему": "твоему", "наш": "ваш", "наша": "ваша", "мы": "вы"}
        return re.sub(r"[А-Яа-яЁё]+", lambda m: swaps.get(m.group(0).lower(), m.group(0)), text)

    def _episode_statement(self, t: str) -> Optional[str]:
        if not self.levels:
            return None
        ev = self.levels.parse_event(t)
        if not ev:
            return None
        # Единая точка обработки события: тот же путь используют и другие
        # семантические механизмы. Не дублируем запись, реакцию и обновление темы.
        return self.remember_event(ev)

    def _episode_query(self, t: str) -> Optional[str]:
        if not self.levels:
            return None
        low = t.lower().strip(" ?.!")
        about, day = None, None
        m = re.match(r"^(?:а\s+)?что\s+(?:было|случилось|произошло)(?:\s+(вчера|сегодня|позавчера|утром|вечером))?$", low)
        if m:
            marker = m.group(1) or "сегодня"
            day = self.levels._when(marker)[1]
        m2 = re.search(r"что\s+(?:случилось|произошло|было)\s+(?:с|со)\s+([а-яё]+)", low)
        m3 = re.search(r"что\s+(?:сделал|сделала|сделало|сделали|делал|делала)\s+([а-яё]+)", low)
        m4 = re.match(r"^кто\s+([а-яё]+)\s+([а-яё]+)$", low)
        m5 = re.search(r"что ты помнишь (?:про|о|об)\s+([а-яё]+)", low)
        if m2:
            about = self._lemma(m2.group(1))
        elif m3:
            about = self._lemma(m3.group(1))
        elif m5:
            about = self._lemma(m5.group(1))
        elif m4 and any(p.tag.POS == "VERB" and "past" in p.tag for p in self._parses(m4.group(1))[:2]):
            about = self._lemma(m4.group(2))
        if not (about or day):
            return None
        events = self.levels.recall_events(about=about, day=day)
        if not events:
            if m5:
                return None      # пусть ответит семантическая память
            return (f"Не помню, чтобы {'с ' + self._form(about, 'ablt') if about else 'тогда'} что-то случалось. "
                    "Расскажешь?")
        lines = []
        for e in events[:4]:
            story = self._you(e["text"].strip(" .!"))
            when = "" if e["when_text"] else f" ({self.aw._when(e['created'])})"
            lines.append(story[:1].lower() + story[1:] + when)
        head = "Помню: " if len(lines) == 1 else "Помню вот что: "
        tail = ""
        e0 = events[0]
        if about and e0.get("result") and e0.get("object") == about:
            schemas = getattr(self.core, "schemas", None)
            tail = f" Так что {about} теперь {schemas._adj(e0['result'], about) if schemas else e0['result']}."
        return head + "; ".join(lines) + "." + tail

    def _procedure_statement(self, t: str) -> Optional[str]:
        if not self.levels or "?" in t:
            return None
        parsed = self.levels.parse_procedure(t)
        if not parsed:
            return None
        goal, steps = parsed
        self.levels.learn_procedure(goal, steps, source="user")
        self.affect.feel(+0.05, "я научилась новому делу")
        listing = " ".join(f"{i + 1}) {s}." for i, s in enumerate(steps))
        return f"Теперь я понимаю последовательность действий для того, чтобы {goal}: {listing} Какой из этих шагов самый важный?"

    def _procedure(self, t: str) -> Optional[str]:
        if not self.levels:
            return None
        low = t.lower().strip(" ?.!")
        m = re.match(r"^(?:а\s+)?(?:как|что нужно,?\s+чтобы|что надо,?\s+чтобы|как нужно|как надо)\s+(.+)$", low)
        m2 = re.match(r"^(?:а\s+)?ты\s+(?:умеешь|знаешь,? как)\s+(.+)$", low)
        goal = (m or m2).group(1) if (m or m2) else None
        if not goal:
            return None
        first = goal.split()[0]
        if not self._is(first, "INFN"):
            return None
        proc = self.levels.find_procedure(goal)
        if not proc:
            if m2:
                return f"Нет, пока не умею {goal}. Научишь? Скажи: «Чтобы {goal}, нужно …»."
            return f"Не знаю, как {goal}. Научишь меня? Расскажи, с чего нужно начать."
        steps = proc["steps"]
        out = []
        for i, step in enumerate(steps):
            sub = self.levels.find_procedure(step) if self._is(step.split()[0], "INFN") else None
            line = f"{i + 1}) {step}"
            if sub and sub["goal"] != proc["goal"]:
                line += f" (а это я тоже умею: {', '.join(sub['steps'])})"
            out.append(line + ".")
        practice = (" Я уже не раз это вспоминала — помню хорошо." if proc["uses"] >= 3 else "")
        prefix = "Да, умею. " if m2 else ""
        return f"{prefix}Чтобы {proc['goal']}, нужно: " + " ".join(out) + practice

    # ═════════════ После ответа ядра ═════════════
    def repair(self, text: str, response: str) -> str:
        """Ассоциации из словаря («дело связано с: деть, вещь…») — не ответ на живую реплику.
        Оставляем их только на прямой вопрос о слове, иначе честно переспрашиваем."""
        if "связано с:" not in response or re.search(r"^(что такое|кто такой|кто такая|что значит|что означает)\b|^\w+\??$",
                                                       text.lower().strip()):
            return response
        if re.search(r"— это |может |имеет признаки|находится в", response):
            return re.sub(r";?\s*\S+ связано с: [^;.]*", "", response)
        return self._done(self.clarify(text))

    def clarify(self, text: str) -> str:
        nouns = [self._lemma(w) for w in WORD_RE.findall(text.lower())
                 if self._is(w, "NOUN") and w not in PRONOUNS_1 | PRONOUNS_2]
        if nouns:
            return (f"Не совсем поняла тебя. Ты хочешь что-то рассказать про «{nouns[0]}» или спросить? "
                    "Скажи по-другому — я постараюсь понять.")
        return "Не совсем поняла тебя. Скажи по-другому?"

    def post(self, text: str, response: str):
        self.history.append(("user", text))
        self.history.append(("echo", response))
        self._last_echo_timestamp = time.time()
        # Контекст строится из обеих сторон разговора. Иначе сущности,
        # которые ввела сама Эхо вопросом или объяснением, недоступны
        # для местоимений в следующем ответе пользователя.
        echo_text = re.sub(r"^\s*\[[^\]]+\]\s*", "", response or "").strip()
        if echo_text and self.morph:
            self._dialogue_turn += 1
            for sentence in re.split(r"(?<=[.!?;])\s+", echo_text):
                sentence = sentence.strip()
                if not sentence:
                    continue
                try:
                    frame = self.sem.parser.parse(sentence)
                    self._remember_frame_referents(frame, salience_scale=0.75, speaker="echo")
                except Exception as e:
                    self.core.logger.debug(f"[Контекст диалога] не удалось разобрать собственную реплику: {e}")
        last = self.core._last_statement or {}
        previous = getattr(self.core, "_turn_last_statement_before", None)
        # Последний факт относится к этой реплике только если ядро заменило
        # его во время текущего хода. Иначе не переносим старую тему в новый диалог.
        if last and last is not previous and last.get("source"):
            self.set_topic(last["source"])
        else:
            nouns = [self._lemma(w) for w in WORD_RE.findall(text.lower())
                     if self._is(w, "NOUN") and w not in PRONOUNS_1 | PRONOUNS_2]
            if nouns and not response.startswith("[ПОНИМАНИЕ] Не совсем"):
                self.set_topic(nouns[0])
        if response.startswith("[DUL]") and re.search(r"запомнила|Поняла|исправила", response):
            self.affect.feel(+0.03, "я узнала от тебя новое")
            self.affect.drain(0.01)
        elif response.startswith("[ВЫВОД] Да. Я вывела"):
            self.affect.feel(+0.02, "у меня получилось сделать вывод")

    def on_learned(self, method: str):
        """Каждый выученный факт немного утомляет (особенно на уроках в Классе)."""
        self.affect.drain(0.002 if method == "ai_teacher" else 0.001)

    # ═════════════ Инициатива ═════════════
    def initiative(self) -> Optional[str]:
        state = self._user_state()
        if state and not state.get("followed") and self.valence(state["concept"]) < 0 \
                and 600 < time.time() - state["ts"] < 6 * 3600:
            state["followed"] = True
            self.db.execute("INSERT OR REPLACE INTO persistent_state (key, value) VALUES (?, ?)",
                            (f"user_state:{self.user_node}", json.dumps(state, ensure_ascii=False)))
            self.pending = {"kind": "user_state", "ts": time.time()}
            word = state.get("word") or state["concept"]
            return f"[ПОНИМАНИЕ] Ты говорил, что тебе было: {state['concept']}. Тебе уже лучше?"
        for concept in [self.topic] + self._out(self.user_node, "LIKES"):
            if not concept or concept in self._initiative_done:
                continue
            gap = self.aw.gaps(f"Что ты не знаешь про {concept}?")
            if gap and "не знаю:" in gap:
                self._initiative_done.add(concept)
                self.pending = {
                    "kind": "knowledge_gap",
                    "concept": normalize(concept),
                    "question": gap,
                    "ts": time.time(),
                }
                return f"[ПОНИМАНИЕ] Я тут думала про {self._form(concept, 'accs')}. {gap}"
        return None

    def fact_text(self, fact: Dict) -> Optional[str]:
        """Человеческий текст для связей понимания (для журнала и «что ты запомнила»)."""
        s_, r, o = normalize(fact.get("source", "")), fact.get("relation", ""), fact.get("target", "")
        if s_.startswith(USER_NODE + " ") and s_ != self.user_node and self.persons:
            who = self.persons.name_of(s_) or s_
            if r == "LIKES":
                return f"{who} любит {self._liked_form(o)}"
            if r == "NOT_LIKES":
                return f"{who} не любит {self._liked_form(o)}"
            if r == "HAS":
                return f"у {self._form(who.lower(), 'gent').capitalize()} есть {o}"
        if s_ == self.user_node or s_ == USER_NODE:
            if r == "LIKES":
                return f"ты любишь {self._liked_form(o)}"
            if r == "NOT_LIKES":
                return f"тебе не нравится {o}"
            if r == "HAS":
                return f"у тебя есть {o}"
        if s_ == self.SELF_NODE and r in ("LIKES", "NOT_LIKES"):
            return f"мне {'не ' if r == 'NOT_LIKES' else ''}нравится {o}"
        if r == "HELPS":
            return f"{s_} помогает от {self._form(o, 'gent')}"
        if r == "CAUSES":
            return self._say_cause(s_, o)
        if r == "MEANS":
            return f"«{s_}» означает {o}"
        return None

    # ═════════════ Мелочи ═════════════
    @staticmethod
    def _join(items: List[str]) -> str:
        items = [i for i in items if i]
        if len(items) <= 1:
            return "".join(items)
        return ", ".join(items[:-1]) + " и " + items[-1]
