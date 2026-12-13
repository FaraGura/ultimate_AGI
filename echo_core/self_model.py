"""Persistent, evidence-grounded self-model for Echo.

This is an architectural scaffold, not a claim of consciousness. It unifies
references to existing subsystems while keeping autobiographical claims tied
to evidence. It deliberately does not invent traits, feelings, memories, or
capabilities.
"""
import json
import time
import uuid
from threading import RLock
from typing import Any, Dict, Optional


_SCHEMA_VERSION = 1
_MAX_OBSERVATIONS = 500


class SelfModel:
    """A persistent model of Echo's identity, state, abilities, history and aims.

    Existing subsystems remain authoritative for their own domains:
      * SelfState: live operational/cognitive state
      * CausalGraph: learned facts and causal relations
      * GoalManager: active intentions/goals
      * EpisodicMemory: dialogue episodes
      * Persons: people and relationship context

    SelfModel stores continuity metadata and evidence-backed self-observations;
    it does not copy entire memories or replace those managers.
    """

    def __init__(self, db, state=None, causal_graph=None, goal_manager=None,
                 episodic_memory=None, persons=None, time_sense=None):
        self.db = db
        self.state = state
        self.causal_graph = causal_graph
        self.goal_manager = goal_manager
        self.episodic_memory = episodic_memory
        self.persons = persons
        self.time_sense = time_sense
        self._lock = RLock()
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS self_model_state (
                   id INTEGER PRIMARY KEY CHECK (id = 1),
                   schema_version INTEGER NOT NULL,
                   payload TEXT NOT NULL,
                   updated_at REAL NOT NULL
               )"""
        )
        self._data = self._load_or_initialize()

    @staticmethod
    def _empty_data():
        now = time.time()
        return {
            "schema_version": _SCHEMA_VERSION,
            "identity": {
                "agent_id": str(uuid.uuid4()),
                "name": "Эхо",
                "created_at": now,
                "continuity_notes": [],
            },
            "capabilities": {},
            "limitations": {},
            "autobiographical_index": [],
            "intentions": [],
            "relationship_notes": {},
            "self_observations": [],
            "last_reflection_at": None,
        }

    def _load_or_initialize(self) -> dict:
        row = self.db.fetchone(
            "SELECT payload FROM self_model_state WHERE id=1"
        )
        if row and row[0]:
            try:
                data = json.loads(row[0])
                if isinstance(data, dict):
                    defaults = self._empty_data()
                    for key, value in defaults.items():
                        data.setdefault(key, value)
                    data["schema_version"] = _SCHEMA_VERSION
                    return data
            except (TypeError, ValueError):
                pass
        data = self._empty_data()
        self._persist(data)
        return data

    def _persist(self, data: Optional[dict] = None) -> None:
        payload = data if data is not None else self._data
        self.db.execute(
            """INSERT INTO self_model_state (id, schema_version, payload, updated_at)
               VALUES (1, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   schema_version=excluded.schema_version,
                   payload=excluded.payload,
                   updated_at=excluded.updated_at""",
            (_SCHEMA_VERSION, json.dumps(payload, ensure_ascii=False), time.time()),
        )

    def snapshot(self) -> dict:
        """Return a detached snapshot plus live references to existing subsystems."""
        with self._lock:
            data = json.loads(json.dumps(self._data, ensure_ascii=False))
        data["live"] = self.observe_live_state()
        if self.time_sense is not None:
            data["temporal"] = self.time_sense.snapshot()
        return data

    def observe_live_state(self) -> dict:
        """Read current subsystem state without changing it."""
        live = {}
        if self.state is not None:
            try:
                live["state"] = self.state.snapshot()
            except Exception:
                live["state"] = None
        if self.goal_manager is not None:
            try:
                goals = self.goal_manager.get_active_goals()
                live["active_goals"] = [
                    {
                        "goal_id": getattr(g, "goal_id", None),
                        "description": getattr(g, "description", str(g)),
                        "priority": getattr(g, "priority", None),
                    }
                    for g in goals
                ]
            except Exception:
                live["active_goals"] = []
        if self.persons is not None:
            try:
                live["current_person"] = self.persons.info(self.persons.current)
            except Exception:
                live["current_person"] = None
        return live

    def set_identity_note(self, note: str, source: str = "experience",
                         confidence: float = 0.5) -> bool:
        """Add a sourced continuity note; never silently overwrite identity."""
        note = (note or "").strip()
        if not note:
            return False
        item = self._evidence_item(note, source, confidence)
        with self._lock:
            self._data["identity"].setdefault("continuity_notes", []).append(item)
            self._persist()
        return True

    def record_capability(self, capability: str, demonstrated_by: str,
                          confidence: float = 0.5) -> bool:
        """Record a demonstrated ability, not an aspirational ability."""
        return self._record_evidence("capabilities", capability, demonstrated_by, confidence)

    def record_limitation(self, limitation: str, observed_in: str,
                          confidence: float = 0.5) -> bool:
        return self._record_evidence("limitations", limitation, observed_in, confidence)

    def _record_evidence(self, section: str, label: str, evidence: str,
                         confidence: float) -> bool:
        label = (label or "").strip()
        evidence = (evidence or "").strip()
        if not label or not evidence:
            return False
        item = self._evidence_item(evidence, "observation", confidence)
        with self._lock:
            self._data.setdefault(section, {}).setdefault(label, []).append(item)
            self._persist()
        return True

    def record_experience(self, description: str, episode_id: Any = None,
                          source: str = "self_observation",
                          confidence: float = 0.5) -> bool:
        """Index a meaningful episode; the episode itself remains in EpisodicMemory."""
        description = (description or "").strip()
        if not description:
            return False
        item = self._evidence_item(description, source, confidence)
        item["episode_id"] = episode_id
        with self._lock:
            self._data["autobiographical_index"].append(item)
            self._data["autobiographical_index"] = self._data["autobiographical_index"][-_MAX_OBSERVATIONS:]
            self._persist()
        return True

    def enrich_experience(self, episode_id: Any, action_record: dict) -> bool:
        """Attach a completed decision/action to its existing dialogue episode.

        The episode remains the source of the full conversation. This index stores
        only a compact account of what Echo chose and actually delivered; a
        pending user outcome is never rewritten as success.
        """
        if episode_id is None or not isinstance(action_record, dict):
            return False
        key = str(episode_id)
        with self._lock:
            entries = self._data.get("autobiographical_index", [])
            for item in reversed(entries):
                if str(item.get("episode_id") or "") == key:
                    item["action_record"] = dict(action_record)
                    item["action_record_at"] = time.time()
                    self._persist()
                    return True
        return False

    def update_experience_outcome(self, episode_id: Any, outcome: str) -> bool:
        """Update an episode's action result only when later feedback arrives."""
        if episode_id is None:
            return False
        outcome = str(outcome or "").strip().lower()
        if outcome not in {"confirmed", "corrected", "unresolved"}:
            return False
        key = str(episode_id)
        with self._lock:
            for item in reversed(self._data.get("autobiographical_index", [])):
                if str(item.get("episode_id") or "") != key:
                    continue
                action = item.get("action_record")
                if not isinstance(action, dict):
                    return False
                action["outcome"] = outcome
                action["outcome_updated_at"] = time.time()
                self._persist()
                return True
        return False

    def recall_experience(self, episode_id: str) -> Optional[dict]:
        """Resolve an autobiographical index entry to its original dialogue episode."""
        if not episode_id or self.episodic_memory is None:
            return None
        with self._lock:
            entries = [
                item for item in self._data.get("autobiographical_index", [])
                if str(item.get("episode_id") or "") == str(episode_id)
            ]
        if not entries:
            return None
        episode = self.episodic_memory.get_episode_by_key(str(episode_id))
        if episode is None:
            return None
        return {"index_entry": dict(entries[-1]), "episode": episode}

    def record_intention(self, description: str, origin: str = "self_generated",
                         status: str = "active", confidence: float = 0.5,
                         goal_id: Any = None) -> bool:
        """Track an intention while preserving whether it came from a user or Echo."""
        description = (description or "").strip()
        if not description:
            return False
        item = self._evidence_item(description, origin, confidence)
        item.update({"status": status, "goal_id": goal_id})
        with self._lock:
            self._data["intentions"].append(item)
            self._data["intentions"] = self._data["intentions"][-_MAX_OBSERVATIONS:]
            self._persist()
        return True

    def record_relationship_note(self, person_node: str, note: str,
                                 source: str = "interaction",
                                 confidence: float = 0.5) -> bool:
        person_node = (person_node or "").strip()
        note = (note or "").strip()
        if not person_node or not note:
            return False
        item = self._evidence_item(note, source, confidence)
        with self._lock:
            self._data["relationship_notes"].setdefault(person_node, []).append(item)
            self._persist()
        return True

    def reflect(self, action: str, expected: str, observed: str,
                evidence: str = "", confidence: float = 0.5) -> dict:
        """Compare an expectation with an outcome and preserve the discrepancy.

        This records a reflection candidate; it does not autonomously rewrite
        personality, beliefs, or goals. A later learning/reasoning policy can
        decide what the discrepancy means.
        """
        action = (action or "").strip()
        expected = (expected or "").strip()
        observed = (observed or "").strip()
        if not action or not expected or not observed:
            return {"recorded": False, "reason": "missing_required_field"}
        item = self._evidence_item(
            evidence or "Ожидание сопоставлено с наблюдаемым результатом.",
            "self_reflection", confidence
        )
        item.update({
            "action": action,
            "expected": expected,
            "observed": observed,
            "match": expected.casefold() == observed.casefold(),
        })
        with self._lock:
            self._data["self_observations"].append(item)
            self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
            self._data["last_reflection_at"] = item["timestamp"]
            self._persist()
        return {"recorded": True, "match": item["match"], "observation": dict(item)}

    @staticmethod
    def _evidence_item(description: str, source: str, confidence: float) -> dict:
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.5
        return {
            "description": description,
            "source": str(source or "unspecified"),
            "confidence": confidence,
            "timestamp": time.time(),
        }

    def explain_self(self) -> dict:
        """Return only grounded self-information; empty fields mean 'not known yet'."""
        snap = self.snapshot()
        return {
            "identity": snap["identity"],
            "known_capabilities": snap["capabilities"],
            "known_limitations": snap["limitations"],
            "autobiographical_index": snap["autobiographical_index"][-20:],
            "intentions": [x for x in snap["intentions"] if x.get("status") == "active"],
            "current_state": snap.get("live", {}),
            "temporal_continuity": snap.get("temporal", {}),
        }
