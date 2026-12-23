"""Hypothesis engine — groups observations by concept_a + relation_type."""

from datetime import datetime
from typing import Dict, List, Optional


class HypothesisEngine:
    HYPOTHESIS_THRESHOLD = 3
    RULE_THRESHOLD = 10

    def __init__(self, db, causal_graph):
        self.db = db
        self.causal_graph = causal_graph
        self._create_tables()
        self._bridge_callback = None  # будет установлен из EchoCore

    def _create_tables(self):
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concept_a TEXT NOT NULL,
                concept_b TEXT NOT NULL,
                relation_type TEXT NOT NULL,
                timestamp REAL,
                context TEXT,
                turn_id TEXT
            )"""
        )
        try:
            self.db.execute("ALTER TABLE observations ADD COLUMN turn_id TEXT")
        except Exception:
            pass
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_observations_turn "
            "ON observations(turn_id, concept_a, concept_b, relation_type) "
            "WHERE turn_id IS NOT NULL AND turn_id<>''"
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS hypotheses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concept_a TEXT NOT NULL,
                concept_b TEXT,
                relation_type TEXT NOT NULL,
                confidence REAL DEFAULT 0.0,
                evidence_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                created_at REAL,
                last_updated REAL,
                rejection_reason TEXT,
                UNIQUE(concept_a, relation_type)
            )"""
        )

    def add_observation(
        self,
        concept_a: str,
        concept_b: str,
        relation_type: str = "enables",
        context: str = "",
        evidence_id: Optional[str] = None,
    ):
        now = datetime.now().timestamp()
        turn_id = str(evidence_id).strip() if evidence_id is not None else None
        turn_id = turn_id or None
        cur = self.db.execute(
            """INSERT OR IGNORE INTO observations
               (concept_a, concept_b, relation_type, timestamp, context, turn_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (concept_a, concept_b, relation_type, now, context, turn_id),
        )
        if cur.rowcount == 1:
            self._update_hypothesis(concept_a, concept_b, relation_type)

    def _count_observations(self, concept_a: str, concept_b: str,
                            relation_type: str) -> int:
        # Считаем только разные контексты одного и того же отношения.
        # Повтор одной записи или другой объект не усиливают эту гипотезу.
        row = self.db.fetchone(
            """SELECT COUNT(DISTINCT NULLIF(TRIM(context), ''))
               FROM observations
               WHERE concept_a = ? AND concept_b = ? AND relation_type = ?""",
            (concept_a, concept_b, relation_type),
        )
        return row[0] if row else 0

    def _update_hypothesis(self, concept_a: str, concept_b: str,
                           relation_type: str):
        # Личный эпизод — свидетельство того, что событие произошло,
        # но сам по себе он не доказывает закономерность или причинный закон.
        if relation_type == "personal_experience":
            return

        count = self._count_observations(concept_a, concept_b, relation_type)
        if count < self.HYPOTHESIS_THRESHOLD:
            return

        confidence = min(0.75, 0.45 + count * 0.03)
        status = "pending"
        now = datetime.now().timestamp()

        existing = self.db.fetchone(
            """SELECT id, concept_b, status FROM hypotheses
               WHERE concept_a = ? AND relation_type = ?""",
            (concept_a, relation_type),
        )

        if existing:
            hyp_id, existing_target, old_status = existing
            # Таблица старого формата допускает только одну гипотезу на пару
            # concept_a/relation. Не подменяем её другим объектом.
            if old_status == "rejected" or existing_target != concept_b:
                return
            self.db.execute(
                """UPDATE hypotheses
                   SET confidence = ?, evidence_count = ?,
                       status = ?, last_updated = ?
                   WHERE id = ?""",
                (confidence, count, status, now, hyp_id),
            )
        else:
            self.db.execute(
                """INSERT INTO hypotheses
                   (concept_a, concept_b, relation_type, confidence, evidence_count,
                    status, created_at, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    concept_a, concept_b, relation_type, confidence, count,
                    status, now, now,
                ),
            )

        # Пока это только кандидат: автоматическая запись правила запрещена.
        # Нужна отдельная проверка/подтверждение, а не один счётчик повторений.
        self.causal_graph.add_edge(concept_a, concept_b, "hypothesis", confidence)

    def get_hypotheses(self, status: Optional[str] = None) -> List[Dict]:
        if status:
            rows = self.db.fetchall(
                "SELECT * FROM hypotheses WHERE status = ? ORDER BY id",
                (status,),
            )
        else:
            rows = self.db.fetchall("SELECT * FROM hypotheses ORDER BY id")

        results = []
        for row in rows:
            results.append({
                "id": row[0],
                "concept_a": row[1],
                "concept_b": row[2],
                "relation_type": row[3],
                "confidence": row[4],
                "evidence_count": row[5],
                "status": row[6],
                "created_at": row[7],
                "last_updated": row[8],
                "rejection_reason": row[9],
            })
        return results