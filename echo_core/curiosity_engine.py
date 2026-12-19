# echo_core/curiosity_engine.py
"""
Curiosity Engine — поиск самостоятельного исследовательского интереса.

Интерес возникает не из незнакомого слова и не из словесного триггера:
две сохранённые смысловые связи должны образовать цепочку, ветвление
или схождение на общем понятии. Кандидат хранится отдельно от фактов.
"""
import hashlib
import json
import time
from utils.utils_logger import get_logger


class CuriosityEngine:
    def __init__(self, causal_graph, crystallization_engine, embedder, db):
        self.causal = causal_graph
        self.crystallization = crystallization_engine
        self.embedder = embedder
        self.db = db
        self.logger = get_logger("Curiosity")
        self._ensure_interest_storage()

    def _ensure_interest_storage(self):
        """Сохраняет найденные смысловые мосты как открытые интересы, не как факты."""
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS curiosity_interests (
                interest_key TEXT PRIMARY KEY,
                anchor TEXT NOT NULL,
                bridge_kind TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                question_text TEXT NOT NULL,
                interest_score REAL NOT NULL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'open',
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL,
                asked_at REAL,
                ask_count INTEGER NOT NULL DEFAULT 0,
                user_reply TEXT,
                reply_relation_json TEXT,
                replied_at REAL,
                reply_status TEXT NOT NULL DEFAULT 'unanswered',
                reflection_json TEXT,
                reflected_at REAL
            )"""
        )
        # Безопасная миграция уже существующей таблицы.
        columns = {
            row[1] for row in self.db.fetchall("PRAGMA table_info(curiosity_interests)")
        }
        for name, definition in (
            ("user_reply", "TEXT"),
            ("reply_relation_json", "TEXT"),
            ("replied_at", "REAL"),
            ("reply_status", "TEXT NOT NULL DEFAULT 'unanswered'"),
            ("reflection_json", "TEXT"),
            ("reflected_at", "REAL"),
        ):
            if name not in columns:
                self.db.execute(
                    f"ALTER TABLE curiosity_interests ADD COLUMN {name} {definition}"
                )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_curiosity_open "
            "ON curiosity_interests(status, interest_score, last_seen)"
        )

    @staticmethod
    def _edge_identity(item):
        source = str(item.get("source") or "").strip().lower()
        relation = str(item.get("relation") or "").strip().upper()
        target = str(item.get("target") or "").strip().lower()
        return source, relation, target

    def discover_dialogue_interest(self, evidence, dialogue_terms=None):
        """Находит нетривиальный мост между уже сохранёнными отношениями.

        Совпадение слов само по себе недостаточно: нужны две разные связи,
        которые сходятся в одном понятии или образуют цепочку. Результат —
        исследовательский вопрос, а не новый факт или причинный вывод.
        """
        now = time.time()
        terms = {
            str(item).strip().lower()
            for item in (dialogue_terms or [])
            if str(item).strip()
        }
        facts = []
        seen = set()
        for raw in evidence or []:
            if not isinstance(raw, dict):
                continue
            identity = self._edge_identity(raw)
            if not all(identity) or identity in seen:
                continue
            try:
                confidence = float(raw.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < 0.35:
                continue
            seen.add(identity)
            facts.append({
                "source": identity[0],
                "relation": identity[1],
                "target": identity[2],
                "confidence": max(0.0, min(1.0, confidence)),
                "observation_id": raw.get("observation_id"),
                "source_text": str(raw.get("source_text") or ""),
                "source_kind": str(raw.get("source_kind") or ""),
            })
        if len(facts) < 2:
            return None

        candidates = []
        for index, left in enumerate(facts):
            for right in facts[index + 1:]:
                bridge = None
                bridge_kind = None
                if left["target"] == right["source"]:
                    bridge, bridge_kind = left["target"], "chain"
                elif right["target"] == left["source"]:
                    bridge, bridge_kind = right["target"], "chain"
                elif left["source"] == right["source"]:
                    bridge, bridge_kind = left["source"], "branch"
                elif left["target"] == right["target"]:
                    bridge, bridge_kind = left["target"], "convergence"
                if not bridge:
                    continue

                endpoints = {
                    left["source"], left["target"],
                    right["source"], right["target"],
                }
                overlap = endpoints & terms
                if not overlap:
                    continue

                relation_diversity = left["relation"] != right["relation"]
                score = min(
                    1.0,
                    0.42 + 0.18 * len(overlap)
                    + 0.12 * relation_diversity
                    + 0.14 * min(left["confidence"], right["confidence"]),
                )
                candidates.append((score, bridge, bridge_kind, left, right))

        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        score, anchor, bridge_kind, left, right = candidates[0]
        evidence_pair = [left, right]
        canonical = json.dumps(
            [anchor, bridge_kind, sorted(self._edge_identity(item) for item in evidence_pair)],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        if bridge_kind == "chain":
            question = (
                f"Я заметила в памяти две связанные записи: «{left['source']} — "
                f"{left['relation']} — {left['target']}» и «{right['source']} — "
                f"{right['relation']} — {right['target']}». Они сходятся на "
                f"«{anchor}». Как ты думаешь, между этими связями есть общий смысл?"
            )
        elif bridge_kind == "branch":
            question = (
                f"В памяти обнаружились две разные связи с «{anchor}»: "
                f"«{left['relation']} → {left['target']}» и "
                f"«{right['relation']} → {right['target']}». "
                "Мне интересно, что объединяет эти свойства или следствия."
            )
        else:
            question = (
                f"Я заметила, что «{left['source']}» и «{right['source']}» "
                f"связаны с одним понятием «{anchor}», но разными отношениями. "
                "Как ты понимаешь это сходство?"
            )

        self.db.execute(
            """INSERT INTO curiosity_interests
               (interest_key, anchor, bridge_kind, evidence_json, question_text,
                interest_score, status, first_seen, last_seen, asked_at, ask_count)
               VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, NULL, 0)
               ON CONFLICT(interest_key) DO UPDATE SET
                 interest_score = MAX(curiosity_interests.interest_score, excluded.interest_score),
                 last_seen = excluded.last_seen""",
            (
                key, anchor, bridge_kind,
                json.dumps(evidence_pair, ensure_ascii=False),
                question, score, now, now,
            ),
        )
        row = self.db.fetchone(
            """SELECT question_text, evidence_json, interest_score, asked_at, status
               FROM curiosity_interests WHERE interest_key = ?""",
            (key,),
        )
        if not row or row[3] is not None or row[4] != "open":
            return None
        try:
            stored_evidence = json.loads(row[1] or "[]")
        except Exception:
            stored_evidence = evidence_pair
        return {
            "kind": "curiosity_interest",
            "interest_key": key,
            "anchor": anchor,
            "bridge_kind": bridge_kind,
            "evidence": stored_evidence,
            "question": row[0],
            "interest_score": float(row[2] or score),
            "status": "open",
            "is_conclusion": False,
        }

    def mark_interest_asked(self, interest_key):
        """Фиксирует факт вопроса, чтобы не повторять его на каждом ходе."""
        if not interest_key:
            return False
        cursor = self.db.execute(
            """UPDATE curiosity_interests
               SET asked_at = ?, ask_count = ask_count + 1
               WHERE interest_key = ? AND status = 'open' AND asked_at IS NULL""",
            (time.time(), str(interest_key)),
        )
        return cursor.rowcount == 1

    def record_interest_reply(self, interest_key, reply_text, discourse_relation):
        """Связывает ответ собеседника с тем исследовательским вопросом, который его вызвал."""
        if not interest_key or not reply_text or not str(reply_text).strip():
            return False
        cursor = self.db.execute(
            """UPDATE curiosity_interests
               SET user_reply = ?, reply_relation_json = ?, replied_at = ?,
                   reply_status = 'pending_reflection'
               WHERE interest_key = ? AND asked_at IS NOT NULL
                 AND reply_status = 'unanswered'""",
            (
                str(reply_text).strip()[:4000],
                json.dumps(discourse_relation or {}, ensure_ascii=False),
                time.time(),
                str(interest_key),
            ),
        )
        # True только если именно этот ответ впервые записан. Иначе старый
        # pending_reflection не должен выдаваться за новый сохранённый ответ.
        return cursor.rowcount == 1

    def get_interest_for_reflection(self, interest_key):
        """Возвращает исходный вопрос, свидетельства и ответ для анализа."""
        if not interest_key:
            return None
        row = self.db.fetchone(
            """SELECT anchor, bridge_kind, evidence_json, question_text,
                      user_reply, reply_relation_json, reply_status
               FROM curiosity_interests WHERE interest_key = ?""",
            (str(interest_key),),
        )
        if not row or row[6] != "pending_reflection":
            return None
        try:
            evidence = json.loads(row[2] or "[]")
        except (TypeError, ValueError):
            evidence = []
        try:
            relation = json.loads(row[5] or "{}")
        except (TypeError, ValueError):
            relation = {}
        return {
            "interest_key": str(interest_key),
            "anchor": row[0],
            "bridge_kind": row[1],
            "evidence": evidence if isinstance(evidence, list) else [],
            "question": row[3],
            "reply": row[4] or "",
            "relation": relation if isinstance(relation, dict) else {},
            "reply_status": row[6],
        }

    def save_interest_reflection(self, interest_key, reflection):
        """Сохраняет разбор ответа, не меняя статус знания и не закрывая интерес."""
        if not interest_key or not isinstance(reflection, dict):
            return False
        cursor = self.db.execute(
            """UPDATE curiosity_interests
               SET reflection_json = ?, reflected_at = ?,
                   reply_status = 'analyzed_pending'
               WHERE interest_key = ? AND reply_status = 'pending_reflection'""",
            (
                json.dumps(reflection, ensure_ascii=False),
                time.time(),
                str(interest_key),
            ),
        )
        return cursor.rowcount == 1

    def analyse_and_ask(self, user_text: str, response_text: str = ""):
        """Совместимость со старым API; лексический опрос отключён.

        Обычный диалог использует discover_dialogue_interest(), которому
        нужны реальные отношения из памяти, а не набор слов из реплики.
        """
        return None

    def micro_crystallize(self, concept: str, user_answer: str):
        """Старый явный помощник кристаллизации; автоматически не вызывается."""
        self.logger.info(
            f"Микро-кристаллизация концепта '{concept}' из ответа пользователя"
        )
        try:
            law = self.crystallization._extract_law_with_qwen(user_answer)
            if law and law.get("core_essence"):
                target = law.get("core_essence", "")[:50]
                if concept and target:
                    self.causal.add_edge(
                        concept, target, "correlation", confidence=0.5
                    )
                    self.logger.info(f"Добавлено ребро: {concept} → {target}")
        except Exception as exc:
            self.logger.error(f"Ошибка микро-кристаллизации: {exc}")
