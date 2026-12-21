# echo_core/belief_manager.py
"""
v1.6: receive() получил необязательный параметр fast_path (по умолчанию False).
Если True, Guardian.stage_a_filter вызывается с fast_path=True, пропуская
тяжёлые проверки (_contradiction_check). Это используется FastImporter
для массовой загрузки доверенных источников (Wikidata, ConceptNet).
"""
import json
import copy
from typing import Optional, Union
from sqlite3 import OperationalError
from echo_core.belief import Belief
from echo_core.conflict import Conflict
from echo_core.guardian import Guardian


class BeliefManager:
    def __init__(self, db, guardian=None):
        self.db = db
        self.guardian = guardian or Guardian(db)

    def receive(self, candidate: Union[dict, Belief],
                return_details: bool = False,
                fast_path: bool = False):
        if isinstance(candidate, dict):
            belief = Belief.from_dict(candidate)
        elif isinstance(candidate, Belief):
            belief = copy.deepcopy(candidate)
        else:
            return {"status": "rejected", "edge_id": None} if return_details else "rejected"

        if not self.guardian.stage_a_filter(belief, fast_path=fast_path):
            return self._result(belief, return_details)

        if belief.context_flags.get("has_conflict"):
            status = self._resolve_conflict(belief)
            belief.status = status
            return self._result(belief, return_details)

        self._persist(belief)
        return self._result(belief, return_details)

    def _result(self, belief: Belief, return_details: bool):
        if return_details:
            return {"status": belief.status, "edge_id": belief.id}
        return belief.status

    def _compare_confidence(self, old_conf: float, old_type: str, new_conf: float, new_type: str) -> str:
        type_order = {"deductive": 4, "inductive": 3, "analogical": 2, "enthymeme": 1, "manual": 0}
        old_rank = type_order.get(old_type, 0)
        new_rank = type_order.get(new_type, 0)

        if old_rank > new_rank:
            return "old"
        elif new_rank > old_rank:
            return "new"
        else:
            return "new" if new_conf > old_conf else "old"

    def _resolve_conflict(self, belief: Belief) -> str:
        old_id = belief.context_flags.get("conflicting_with_id")
        if not old_id:
            self._persist(belief)
            return belief.status

        old_row = self.db.fetchone(
            "SELECT confidence_score, certainty_type FROM graph_edges WHERE edge_id = ?",
            (old_id,)
        )
        if not old_row:
            self._persist(belief)
            return belief.status

        old_confidence, old_certainty = old_row
        winner = self._compare_confidence(
            old_confidence, old_certainty,
            belief.confidence, belief.certainty_type
        )

        if winner == "old":
            persisted = self._persist_in_transaction(belief, old_id, is_superseded=False)
            return "conflicted" if persisted else "error"
        persisted = self._persist_in_transaction(belief, old_id, is_superseded=True)
        return "active" if persisted else "error"

    def _persist_in_transaction(self, belief: Belief, old_id: str, is_superseded: bool) -> bool:
        try:
            with self.db.transaction():
                self._persist_raw(belief)
                if belief.id is None:
                    raise ValueError("Не удалось получить ID для нового убеждения")

                conflict = Conflict(
                    belief_a_id=old_id,
                    belief_b_id=belief.id,
                    conflict_type="logical_opposition"
                )
                self._persist_conflict(conflict)
                belief.context_flags["conflict_id"] = conflict.id

                if is_superseded:
                    self.db.execute("UPDATE graph_edges SET status = 'superseded' WHERE edge_id = ?", (old_id,))
                else:
                    self.db.execute("UPDATE graph_edges SET status = 'conflicted' WHERE edge_id = ?", (old_id,))
            return True
        except Exception as e:
            print(f"[BeliefManager] Ошибка в конфликтной транзакции: {e}")
            belief.status = "error"
            belief.context_flags["persist_error"] = str(e)
            return False

    def _persist(self, belief: Belief) -> None:
        try:
            self._persist_raw(belief)
        except Exception as e:
            print(f"[BeliefManager] Ошибка сохранения убеждения: {e}")
            belief.status = "error"
            belief.context_flags["persist_error"] = str(e)

    def _persist_raw(self, belief: Belief) -> None:
        import uuid
        from echo_core.causal_graph import normalize

        for node in belief.context_flags.get("unresolved_nodes", []):
            if isinstance(node, str):
                self.db.execute(
                    "INSERT OR IGNORE INTO graph_nodes (node_id, node_type) VALUES (?, 'unknown')",
                    (normalize(node),)
                )

        existing = self.db.fetchone(
            """SELECT edge_id, confidence_score, provenance FROM graph_edges
               WHERE source_node_id = ? AND target_node_id = ? AND relation_type = ?
                 AND (status IS NULL OR status NOT IN ('rejected', 'outdated', 'superseded'))
               LIMIT 1""",
            (normalize(belief.source), normalize(belief.target), belief.relation)
        )
        if existing:
            edge_id, old_conf, old_provenance = existing
            try:
                previous = json.loads(old_provenance) if old_provenance else {}
            except (TypeError, ValueError):
                previous = {"legacy_source": str(old_provenance)} if old_provenance else {}
            current = belief.provenance if isinstance(belief.provenance, dict) else {
                "source": str(belief.provenance or "")
            }
            previous_sources = previous.get("sources", [previous] if previous else [])
            current_sources = current.get("sources", [current])
            merged_sources = []
            seen_sources = set()
            for source_record in previous_sources + current_sources:
                marker = json.dumps(source_record, ensure_ascii=False, sort_keys=True)
                if marker not in seen_sources:
                    seen_sources.add(marker)
                    merged_sources.append(source_record)
            merged_provenance = dict(previous)
            if not merged_provenance:
                merged_provenance = dict(current)
            merged_provenance["sources"] = merged_sources
            self.db.execute(
                "UPDATE graph_edges SET confidence_score = ?, provenance = ? WHERE edge_id = ?",
                (max(float(old_conf or 0.0), float(belief.confidence)),
                 json.dumps(merged_provenance, ensure_ascii=False), edge_id)
            )
            belief.id = edge_id
            return

        edge_id = str(uuid.uuid4())
        self.db.execute(
            """INSERT INTO graph_edges
               (edge_id, source_node_id, target_node_id, relation_type, confidence_score,
                certainty_type, status, quantifier, provenance, context_flags_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                edge_id,
                normalize(belief.source),
                normalize(belief.target),
                belief.relation,
                belief.confidence,
                belief.certainty_type,
                belief.status,
                belief.quantifier,
                json.dumps(belief.provenance, ensure_ascii=False),
                json.dumps(belief.context_flags, ensure_ascii=False),
            )
        )
        belief.id = edge_id

    def _persist_conflict(self, conflict: Conflict) -> None:
        existing = self.db.fetchone(
            "SELECT id FROM graph_conflicts WHERE belief_a_id = ? AND belief_b_id = ?",
            (conflict.belief_a_id, conflict.belief_b_id)
        )
        if existing:
            conflict.id = existing[0]
            return

        cursor = self.db.execute(
            "INSERT INTO graph_conflicts (belief_a_id, belief_b_id, conflict_type, resolution_status) VALUES (?, ?, ?, ?)",
            (conflict.belief_a_id, conflict.belief_b_id, conflict.conflict_type, conflict.resolution_status)
        )
        conflict.id = cursor.lastrowid
