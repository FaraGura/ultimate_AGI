"""Опыт выражения мысли: сопоставление формулировок без заучивания фраз.

Модуль хранит отдельные речевые события, их смысловые представления,
происхождение и явные свидетельства обратной связи. Сам по себе факт,
что собеседник понял фразу или промолчал, не считается оценкой её качества.
"""
import json
import re
import time
from typing import Any, Dict, List, Optional

from echo_core.causal_graph import normalize


class ExpressionLearning:
    SOURCES = {"user", "echo", "book", "external"}

    def __init__(self, core):
        self.core = core
        self.db = core.db
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS speech_realizations (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   occurred_at REAL NOT NULL,
                   source TEXT NOT NULL,
                   author TEXT DEFAULT '',
                   source_ref TEXT DEFAULT '',
                   text TEXT NOT NULL,
                   meaning_key TEXT NOT NULL,
                   meaning_json TEXT NOT NULL,
                   form_json TEXT NOT NULL,
                   action_id INTEGER
               )"""
        )
        self.db.execute(
            """CREATE INDEX IF NOT EXISTS idx_speech_realizations_meaning
               ON speech_realizations(meaning_key, occurred_at)"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS speech_expression_feedback (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   realization_id INTEGER NOT NULL,
                   recorded_at REAL NOT NULL,
                   kind TEXT NOT NULL,
                   evidence TEXT NOT NULL,
                   evidence_source TEXT NOT NULL,
                   confidence REAL NOT NULL,
                   FOREIGN KEY(realization_id) REFERENCES speech_realizations(id)
               )"""
        )
        self.db.execute(
            """CREATE INDEX IF NOT EXISTS idx_speech_feedback_realization
               ON speech_expression_feedback(realization_id, recorded_at)"""
        )

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)

    def _meaning(self, frame, source: str = "user") -> List[Dict[str, Any]]:
        """Смысловой ключ не содержит поверхностных словоформ и пунктуации."""
        u = getattr(self.core, "understanding", None)
        if u is None or getattr(u, "sem", None) is None or frame is None:
            return []
        sem = u.sem
        try:
            props = sem.props(frame)
        except Exception:
            return []
        result = []
        for prop in props:
            subject = prop.s
            # Участники нормализуются по референту, а не по местоимению:
            # «я» и «ты» остаются разными людьми, даже если фразы меняют перспективу.
            # Parser разбирает текст с точки зрения входящего собеседника.
            # При записи собственной реплики Echo перспектива инвертируется.
            if source == "echo":
                self_node, speaker_node = "@user", "@echo"
            elif source == "book":
                self_node, speaker_node = "@reader", "@author"
            else:
                self_node, speaker_node = "@echo", "@user"
            if subject == sem.SELF:
                subject = self_node
            elif subject == sem.speaker:
                subject = speaker_node
            target = prop.o
            if target == sem.SELF:
                target = self_node
            elif target == sem.speaker:
                target = speaker_node
            result.append({
                "subject": normalize(str(subject or "")),
                "relation": str(prop.rel or ""),
                "object": normalize(str(target or "")),
                "negated": bool(prop.neg),
                "time": normalize(str(prop.time or "")),
            })
        return sorted(result, key=lambda item: (
            item["subject"], item["relation"], item["object"],
            item["negated"], item["time"]
        ))

    @staticmethod
    def _form(frame, text: str) -> Dict[str, Any]:
        words = re.findall(r"[А-Яа-яЁёA-Za-z-]+", text or "")
        refs = [getattr(frame, name, None) for name in ("subj", "obj", "nominal", "experiencer")]
        modifiers = sum(len(getattr(ref, "mods", []) or []) for ref in refs if ref is not None)
        modifiers += len(getattr(frame, "nominal_properties", []) or [])
        adjuncts = getattr(frame, "adjuncts", []) or []
        return {
            "speech_act": str(getattr(frame, "act", "") or ""),
            "predicate_pos": str(getattr(frame, "pred_pos", "") or ""),
            "tense": str(getattr(frame, "tense", "") or ""),
            "copula": bool(getattr(frame, "copula", False)),
            "negated": bool(getattr(frame, "neg", False)),
            "word_count": len(words),
            "modifier_count": modifiers,
            "adjunct_count": len(adjuncts),
            "has_subordinate_clause": bool(getattr(frame, "sub", {}) or {}),
            "has_question_word": bool(getattr(frame, "wh", None)),
        }

    def record_text(self, text: str, source: str, author: str = "",
                    source_ref: str = "", action_id: Optional[int] = None) -> Optional[int]:
        """Записывает одно речевое событие, если парсер извлёк осмысленное содержание.

        source='book' предназначен для будущего чтения книг; импорт текста
        не равен подтверждению правильности или естественности его формулировок.
        """
        text = (text or "").strip()
        if not text or source not in self.SOURCES:
            return None
        u = getattr(self.core, "understanding", None)
        if u is None or getattr(u, "sem", None) is None:
            return None
        try:
            frame = u.sem.parser.parse(text)
            meaning = self._meaning(frame, source=source)
            if not meaning:
                return None
            form = self._form(frame, text)
            meaning_json = self._json(meaning)
            meaning_key = self._json(meaning)
            self.db.execute(
                """INSERT INTO speech_realizations
                   (occurred_at, source, author, source_ref, text, meaning_key,
                    meaning_json, form_json, action_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (time.time(), source, str(author or ""), str(source_ref or ""),
                 text, meaning_key, meaning_json, self._json(form), action_id)
            )
            row = self.db.fetchone("SELECT last_insert_rowid()")
            return int(row[0]) if row else None
        except Exception as exc:
            logger = getattr(self.core, "logger", None)
            if logger:
                logger.debug(f"[Речь] не удалось сохранить речевой опыт: {exc}")
            return None

    def compare_text(self, text: str, limit: int = 12, source: str = "user") -> List[Dict[str, Any]]:
        """Возвращает другие формулировки той же извлечённой мысли.

        Сходство здесь строго семантическое по текущему парсеру. Нет совпадения —
        нет сравнения: модуль не должен объявлять разные мысли одинаковыми.
        """
        u = getattr(self.core, "understanding", None)
        if u is None or getattr(u, "sem", None) is None:
            return []
        try:
            frame = u.sem.parser.parse(text)
            meaning = self._meaning(frame, source=source)
            if not meaning:
                return []
            key = self._json(meaning)
            rows = self.db.fetchall(
                """SELECT id, occurred_at, source, author, source_ref, text, form_json
                   FROM speech_realizations
                   WHERE meaning_key=? ORDER BY occurred_at DESC LIMIT ?""",
                (key, max(1, min(int(limit), 100)))
            )
            current_form = self._form(frame, text)
            examples = []
            for row in rows:
                example_form = json.loads(row[6] or "{}")
                changed = {
                    key: {"current": current_form.get(key), "example": example_form.get(key)}
                    for key in current_form
                    if current_form.get(key) != example_form.get(key)
                }
                feedback_rows = self.db.fetchall(
                    """SELECT kind, evidence, evidence_source, confidence
                       FROM speech_expression_feedback
                       WHERE realization_id=? ORDER BY recorded_at""",
                    (row[0],)
                )
                examples.append({
                    "id": row[0], "occurred_at": row[1], "source": row[2],
                    "author": row[3], "source_ref": row[4], "text": row[5],
                    "form": example_form, "structural_differences": changed,
                    "feedback": [
                        {"kind": item[0], "evidence": item[1],
                         "source": item[2], "confidence": item[3]}
                        for item in feedback_rows
                    ]
                })
            return examples
        except Exception:
            return []

    def ingest_book_text(self, text: str, author: str = "",
                         source_ref: str = "") -> List[int]:
        """Добавляет предложения книги как отдельные речевые события.

        Это пока интерфейс для будущего книжного читателя, а не сам механизм
        чтения файлов. Заголовки и фрагменты, которые парсер не понял,
        пропускаются; авторский текст не считается эталоном автоматически.
        """
        sentence_pattern = re.compile(r"(?<=[.!?…])\\s+(?=[А-ЯЁA-Z«\"—])")
        sentences = [part.strip() for part in sentence_pattern.split(text or "") if part.strip()]
        saved = []
        for index, sentence in enumerate(sentences, 1):
            ref = f"{source_ref}#sentence={index}" if source_ref else f"sentence={index}"
            item_id = self.record_text(sentence, "book", author=author, source_ref=ref)
            if item_id is not None:
                saved.append(item_id)
        return saved

    def record_feedback(self, realization_id: int, kind: str, evidence: str,
                        evidence_source: str, confidence: float) -> bool:
        """Сохраняет явное свидетельство; не превращает его автоматически в оценку."""
        allowed = {"understood", "misunderstood", "correction", "preferred",
                   "rejected", "context_fit", "context_mismatch"}
        if kind not in allowed or not evidence or not evidence_source:
            return False
        try:
            exists = self.db.fetchone(
                "SELECT 1 FROM speech_realizations WHERE id=?", (int(realization_id),)
            )
            if not exists:
                return False
            self.db.execute(
                """INSERT INTO speech_expression_feedback
                   (realization_id, recorded_at, kind, evidence, evidence_source, confidence)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (int(realization_id), time.time(), kind, evidence[:2000],
                 evidence_source[:100], max(0.0, min(float(confidence), 1.0)))
            )
            return True
        except Exception:
            return False

    def examples_for(self, realization_id: int) -> List[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT meaning_key FROM speech_realizations WHERE id=?", (int(realization_id),)
        )
        if not row:
            return []
        return self.compare_text_by_key(row[0], exclude_id=int(realization_id))

    def compare_text_by_key(self, meaning_key: str, limit: int = 20,
                            exclude_id: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = """SELECT id, occurred_at, source, author, source_ref, text, form_json
                 FROM speech_realizations WHERE meaning_key=?"""
        args: List[Any] = [meaning_key]
        if exclude_id is not None:
            sql += " AND id<>?"
            args.append(int(exclude_id))
        sql += " ORDER BY occurred_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 100)))
        rows = self.db.fetchall(sql, tuple(args))
        return [{
            "id": row[0], "occurred_at": row[1], "source": row[2],
            "author": row[3], "source_ref": row[4], "text": row[5],
            "form": json.loads(row[6] or "{}")
        } for row in rows]
