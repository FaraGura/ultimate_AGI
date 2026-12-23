"""Persistent, evidence-grounded self-model for Echo.

This is an architectural scaffold, not a claim of consciousness. It unifies
references to existing subsystems while keeping autobiographical claims tied
to evidence. It deliberately does not invent traits, feelings, memories, or
capabilities.
"""
import json
import time
from datetime import datetime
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
        self._reconcile_autobiographical_index()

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
            "decision_patterns": {},
            "epistemic_positions": {},
            "position_history": [],
            "position_changes": [],
            "memory_safety": {
                "life_history_deletion": "disabled_by_policy",
                "life_history_ledger": "append_only_sqlite_with_sha256",
                "autobiographical_index": "bounded_cache_rebuilt_from_life_history",
                "automatic_life_pruning": False,
                "position_history": "append_only",
                "belief_revision": "supersede_with_provenance",
            },
            "sleep_reflections": {},
            "temporal_reflections": {},
            "causal_reflections": {},
            "sleep_tasks": {},
            "intentions": [],
            "relationship_notes": {},
            "self_observations": [],
            "self_state_history": [],
            "self_history_reflections": {},
            "self_history_questions": {},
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
                    # Merge nested policy defaults as well: setdefault alone would leave older installations without newly added guards.
                    stored_policy = data.get("memory_safety")
                    if not isinstance(stored_policy, dict):
                        stored_policy = {}
                    data["memory_safety"] = {
                        **defaults["memory_safety"],
                        **stored_policy,
                    }
                    data["schema_version"] = _SCHEMA_VERSION
                    return data
            except (TypeError, ValueError):
                pass
        data = self._empty_data()
        self._persist(data)
        return data

    def _reconcile_autobiographical_index(self) -> int:
        """Rebuild missing lightweight references from the protected life ledger."""
        if self.episodic_memory is None:
            return 0
        getter = getattr(self.episodic_memory, "get_life_history_index", None)
        if not callable(getter):
            return 0
        try:
            ledger_items = getter()
        except Exception:
            return 0
        added = 0
        with self._lock:
            index = self._data.setdefault("autobiographical_index", [])
            known = {
                str(item.get("episode_id"))
                for item in index
                if isinstance(item, dict) and item.get("episode_id") is not None
            }
            for record in ledger_items:
                key = str(record.get("episode_id") or "")
                if not key or key in known:
                    continue
                created = record.get("created")
                try:
                    timestamp = datetime.fromisoformat(str(created)).timestamp()
                except (TypeError, ValueError, OverflowError):
                    timestamp = time.time()
                index.append({
                    "description": "Диалоговый эпизод из защищённой истории жизни.",
                    "source": "life_history_recovery",
                    "confidence": 0.5,
                    "timestamp": timestamp,
                    "episode_id": key,
                    "recovered_from_ledger": True,
                })
                known.add(key)
                added += 1
            index.sort(key=lambda item: float(item.get("timestamp", 0.0)))
            # This is a working cache only; older source episodes remain independently recoverable from the append-only life…
            bounded_index = index[-_MAX_OBSERVATIONS:]
            if added or len(bounded_index) != len(index):
                self._data["autobiographical_index"] = bounded_index
                self._persist()
        return added

    def verify_life_history(self) -> dict:
        """Expose integrity status of the immutable episode journal."""
        if self.episodic_memory is None:
            return {"available": False, "integrity_ok": None}
        verifier = getattr(self.episodic_memory, "life_history_status", None)
        if not callable(verifier):
            return {"available": False, "integrity_ok": None}
        try:
            return {"available": True, **verifier()}
        except Exception as exc:
            return {"available": True, "integrity_ok": False, "error": str(exc)}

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

    def record_self_state_observation(self, source: str = "dialogue",
                                      episode_id: Any = None,
                                      force_boundary: bool = False) -> bool:
        """Append a factual snapshot when Echo's operational self-state changes.

        This records continuity and change; it does not convert temporary mood,
        energy, or cognitive mode into permanent personality traits.
        """
        live = self.observe_live_state()
        state = live.get("state") if isinstance(live, dict) else None
        if not isinstance(state, dict):
            return False
        personality = state.get("personality") or {}
        cognitive = state.get("cognitive") or {}
        goals = live.get("active_goals") or []
        snapshot = {
            "personality": {
                key: personality.get(key)
                for key in ("name", "mood", "energy", "logic", "creativity",
                            "stability", "curiosity", "valence")
                if key in personality
            },
            "cognitive": {
                key: cognitive.get(key)
                for key in ("mode", "autonomy_index", "autonomy_lock")
                if key in cognitive
            },
            "focus_concept": state.get("focus_concept"),
            "active_goals": [
                {"goal_id": item.get("goal_id"), "description": item.get("description")}
                for item in goals if isinstance(item, dict)
            ],
        }
        signature = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
        now = time.time()
        with self._lock:
            history = self._data.setdefault("self_state_history", [])
            if episode_id is not None:
                episode_key = str(episode_id)
                if any(str(item.get("episode_id") or "") == episode_key for item in history):
                    return False
            previous = history[-1] if history else None
            if previous and previous.get("signature") == signature and not force_boundary:
                return False
            previous_snapshot = previous.get("snapshot") if previous else None
            changed = []
            if isinstance(previous_snapshot, dict):
                for key in snapshot:
                    if previous_snapshot.get(key) != snapshot.get(key):
                        changed.append(key)
            elapsed = None
            if previous:
                try:
                    elapsed = max(0.0, now - float(previous.get("observed_at", now)))
                except (TypeError, ValueError):
                    elapsed = None
            item = {
                "observed_at": now,
                "source": str(source or "unspecified"),
                "episode_id": episode_id,
                "snapshot": snapshot,
                "signature": signature,
                "changed_dimensions": changed,
                "elapsed_since_previous_observation": elapsed,
                "boundary": bool(force_boundary),
                "status": "observed",
            }
            history.append(item)
            # A compact self-observation points to the full state-history entry.
            if previous and changed:
                dimensions = ", ".join(changed)
                self._data.setdefault("self_observations", []).append({
                    "description": "Наблюдаемое изменение моего состояния: " + dimensions + ".",
                    "source": "self_state_history",
                    "confidence": 1.0,
                    "timestamp": now,
                    "episode_id": episode_id,
                    "status": "observation",
                    "changed_dimensions": changed,
                })
            self._persist()
        return True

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
            entries = self._data.setdefault("autobiographical_index", [])
            if episode_id is not None:
                key = str(episode_id)
                if any(str(existing.get("episode_id") or "") == key for existing in entries):
                    return True
            # This is only a bounded working cache.
            entries.append(item)
            self._data["autobiographical_index"] = entries[-_MAX_OBSERVATIONS:]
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
                if str(item.get("episode_id") or "") != key:
                    continue
                previous = item.get("action_record")
                if isinstance(previous, dict):
                    # Повторное сохранение того же завершённого хода не должно повторно увеличивать статистику наблюдений.
                    item["action_record"] = {**previous, **dict(action_record)}
                    item["action_record_at"] = time.time()
                    self._persist()
                    return True
                record = dict(action_record)
                pattern_key = self._decision_pattern_key(record)
                record["pattern_key"] = pattern_key
                item["action_record"] = record
                item["action_record_at"] = time.time()
                patterns = self._data.setdefault("decision_patterns", {})
                pattern = patterns.setdefault(pattern_key, {
                    "intent": record.get("intent", "unknown"),
                    "mechanism": record.get("mechanism", "unknown"),
                    "mode": record.get("mode", "unknown"),
                    "delivered": 0,
                    "pending": 0,
                    "confirmed": 0,
                    "corrected": 0,
                    "unassessed": 0,
                    "evidence_episode_ids": [],
                    "first_seen_at": time.time(),
                    "last_seen_at": time.time(),
                })
                pattern["delivered"] = int(pattern.get("delivered", 0)) + 1
                if record.get("outcome") == "pending":
                    pattern["pending"] = int(pattern.get("pending", 0)) + 1
                evidence = pattern.setdefault("evidence_episode_ids", [])
                if key not in evidence:
                    evidence.append(key)
                    del evidence[:-12]
                pattern["last_seen_at"] = time.time()
                self._persist()
                return True
        return False

    @staticmethod
    def _position_key(subject: str, predicate: str) -> str:
        return "::".join(str(part or "").strip().lower() for part in (subject, predicate))

    def record_epistemic_position(self, subject: str, predicate: str, value: str,
                                  polarity: bool, evidence: str,
                                  episode_id: Any = None,
                                  confidence: float = 0.85) -> Optional[dict]:
        """Record a position only after explicit feedback; preserve prior views.

        A changed position is a historical transition, not deletion of the old
        one. The supplied evidence remains attached to the transition.
        """
        subject = str(subject or "").strip()
        predicate = str(predicate or "").strip()
        value = str(value or "").strip()
        evidence = str(evidence or "").strip()
        if not subject or not predicate or not value or not evidence:
            return None
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.5
        key = self._position_key(subject, predicate)
        now = time.time()
        position = {
            "subject": subject, "predicate": predicate, "value": value,
            "polarity": bool(polarity), "confidence": confidence,
            "evidence": evidence[:500], "episode_id": episode_id,
            "observed_at": now, "source": "explicit_feedback",
        }
        with self._lock:
            positions = self._data.setdefault("epistemic_positions", {})
            previous = positions.get(key)
            change = None
            same = previous is not None and (
                str(previous.get("value", "")).strip().lower() == value.lower()
                and bool(previous.get("polarity", True)) == bool(polarity)
            )
            history_item = {
                "position_id": str(uuid.uuid4()),
                **position,
                "record_type": "explicitly_assessed_position",
            }
            self._data.setdefault("position_history", []).append(history_item)
            if previous is not None and not same:
                change = {
                    "change_id": str(uuid.uuid4()),
                    "subject": subject, "predicate": predicate,
                    "from": dict(previous), "to": dict(position),
                    "reason_evidence": evidence[:500],
                    "episode_id": episode_id,
                    "status": "observed_change",
                    "recorded_at": now,
                    "memory_action": "new_version_preserved_old",
                }
                # This is an append-only life record.
                self._data.setdefault("position_changes", []).append(change)
            positions[key] = position
            self._persist()
            return json.loads(json.dumps(change, ensure_ascii=False)) if change else None

    def position_change_snapshot(self, limit: int = 30) -> list:
        with self._lock:
            return json.loads(json.dumps(
                self._data.get("position_changes", [])[-max(1, int(limit)):],
                ensure_ascii=False,
            ))

    def position_history_snapshot(self, limit: int = 50) -> list:
        with self._lock:
            return json.loads(json.dumps(
                self._data.get("position_history", [])[-max(1, int(limit)):],
                ensure_ascii=False,
            ))

    def memory_retention_policy(self) -> dict:
        """Return the non-destructive policy for autobiographical continuity."""
        with self._lock:
            policy = dict(self._data.get("memory_safety") or {})
        policy.setdefault("life_history_deletion", "disabled_by_policy")
        policy.setdefault("automatic_life_pruning", False)
        policy.setdefault("position_history", "append_only")
        return policy

    @staticmethod
    def _decision_pattern_key(record: dict) -> str:
        """Stable grouping key; it groups observed behavior, not personality traits."""
        parts = [
            str(record.get("intent") or "unknown").strip().lower(),
            str(record.get("mechanism") or "unknown").strip().lower(),
            str(record.get("mode") or "unknown").strip().lower(),
        ]
        return "::".join(parts)

    def decision_pattern_snapshot(self) -> dict:
        """Return aggregate evidence about decisions without scanning episodes."""
        with self._lock:
            return json.loads(json.dumps(self._data.get("decision_patterns", {}), ensure_ascii=False))

    def reflect_on_self_history(self, min_repetitions: int = 3) -> list:
        """Find recurring behavioral tendencies from Echo's recorded decisions.

        A repeated strategy is only a candidate pattern, not a personality
        diagnosis. Alternatives remain attached as variation/counter-evidence;
        no live personality weights or response policies are changed.
        """
        threshold = max(3, int(min_repetitions))
        with self._lock:
            patterns = self._data.get("decision_patterns", {})
            reflections = self._data.setdefault("self_history_reflections", {})
            by_intent = {}
            for key, pattern in patterns.items():
                intent = str(pattern.get("intent") or "").strip()
                if not intent or intent.lower() == "unknown":
                    continue
                by_intent.setdefault(intent, []).append((key, pattern))

            created = []
            for key, pattern in patterns.items():
                intent = str(pattern.get("intent") or "").strip()
                mechanism = str(pattern.get("mechanism") or "").strip()
                mode = str(pattern.get("mode") or "").strip()
                if not intent or not mechanism or not mode:
                    continue
                if any(value.lower() == "unknown" for value in (intent, mechanism, mode)):
                    continue

                try:
                    delivered = int(pattern.get("delivered", 0))
                except (TypeError, ValueError):
                    delivered = 0
                episode_ids = list(dict.fromkeys(
                    str(value) for value in (pattern.get("evidence_episode_ids") or [])
                    if value is not None and str(value).strip()
                ))
                # Aggregate counts alone are insufficient: require several independently identifiable episodes as direct provenance.
                if delivered < threshold or len(episode_ids) < threshold:
                    continue

                alternatives = []
                for other_key, other in by_intent.get(intent, []):
                    if other_key == key:
                        continue
                    other_ids = list(dict.fromkeys(
                        str(value) for value in (other.get("evidence_episode_ids") or [])
                        if value is not None and str(value).strip()
                    ))
                    if not other_ids:
                        continue
                    alternatives.append({
                        "pattern_key": other_key,
                        "mechanism": other.get("mechanism", "unknown"),
                        "mode": other.get("mode", "unknown"),
                        "delivered": int(other.get("delivered", 0) or 0),
                        "evidence_episode_ids": other_ids,
                    })

                first_seen = pattern.get("first_seen_at")
                last_seen = pattern.get("last_seen_at")
                signature_payload = {
                    "delivered": delivered,
                    "episode_ids": sorted(episode_ids),
                    "alternatives": [
                        (item["pattern_key"], item["delivered"],
                         tuple(sorted(item["evidence_episode_ids"])))
                        for item in alternatives
                    ],
                }
                signature = json.dumps(
                    signature_payload, ensure_ascii=False, sort_keys=True
                )
                previous = reflections.get(key, {})
                if previous.get("signature") == signature:
                    continue

                # Alternative strategies for the same intent are retained as evidence of flexibility, not automatically treated…
                confidence = min(0.65, len(episode_ids) / (len(episode_ids) + 2.0))
                interpretation = (
                    f"В моём опыте повторяется способ действия: намерение «{intent}», "
                    f"механизм «{mechanism}», режим «{mode}». "
                    f"Он отмечен в {len(episode_ids)} разных эпизодах; "
                    "это предварительная поведенческая тенденция, а не установленная черта."
                )
                item = {
                    "pattern_key": key,
                    "intent": intent,
                    "mechanism": mechanism,
                    "mode": mode,
                    "interpretation": interpretation,
                    "delivered": delivered,
                    "distinct_episode_count": len(episode_ids),
                    "evidence_episode_ids": episode_ids,
                    "alternative_evidence": alternatives,
                    "first_seen_at": first_seen,
                    "last_seen_at": last_seen,
                    "confidence": confidence,
                    "signature": signature,
                    "status": "candidate",
                    "candidate_type": "behavioral_tendency",
                    "truth_assessed": False,
                    "promoted": False,
                    "timestamp": time.time(),
                }
                reflections[key] = item
                self._data.setdefault("self_observations", []).append({
                    "description": interpretation,
                    "source": "self_history_reflection",
                    "confidence": confidence,
                    "timestamp": item["timestamp"],
                    "evidence_episode_ids": episode_ids,
                    "alternative_evidence": alternatives,
                    "pattern_key": key,
                    "candidate_type": "behavioral_tendency",
                    "status": "candidate",
                })
                created.append(dict(item))

            if created:
                self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
                self._data["last_reflection_at"] = max(
                    item["timestamp"] for item in created
                )
                self._persist()
            return created

    def next_self_history_question(self) -> str:
        """Expose one evidence-grounded question about a recurring choice.

        The question is composed from an observed intent, mechanism, mode and
        available alternatives. It is not a personality verdict or a request
        for the person to approve a predetermined trait.
        """
        with self._lock:
            questions = self._data.setdefault("self_history_questions", {})
            # An unanswered question stays pending instead of being repeated every time the proactive pulse fires.
            for item in questions.values():
                if item.get("status") == "pending" and item.get("delivered"):
                    return ""
                if item.get("status") == "pending":
                    item["delivered"] = True
                    item["delivered_at"] = time.time()
                    self._persist()
                    return str(item.get("text") or "")

            reflections = self._data.get("self_history_reflections", {})
            candidates = sorted(
                reflections.items(),
                key=lambda pair: float(pair[1].get("timestamp") or 0.0),
                reverse=True,
            )
            for key, candidate in candidates:
                if candidate.get("status") != "candidate":
                    continue
                signature = str(candidate.get("signature") or "")
                if not signature:
                    continue
                existing = questions.get(key)
                if existing and existing.get("signature") == signature:
                    continue
                intent = str(candidate.get("intent") or "").strip()
                mechanism = str(candidate.get("mechanism") or "").strip()
                mode = str(candidate.get("mode") or "").strip()
                if not all((intent, mechanism, mode)):
                    continue

                alternatives = candidate.get("alternative_evidence") or []
                alternative_text = ""
                if alternatives:
                    alternatives = [
                        item for item in alternatives
                        if isinstance(item, dict)
                        and str(item.get("mechanism") or "").strip()
                    ]
                    if alternatives:
                        names = list(dict.fromkeys(
                            str(item.get("mechanism")).strip()
                            for item in alternatives
                        ))
                        if names:
                            alternative_text = (
                                " Я также встречала другие способы: "
                                + ", ".join(f"«{name}»" for name in names[:3])
                                + "."
                            )
                question = (
                    f"Я заметила, что, когда стремлюсь «{intent}», "
                    f"то в нескольких эпизодах выбирала «{mechanism}» "
                    f"в режиме «{mode}»."
                    + alternative_text
                    + " Пока я не понимаю, какие обстоятельства определяют этот выбор. "
                    "Что, по-твоему, может стоять за ним? "
                    "И в каких условиях мне стоило бы выбрать другой способ — "
                    "или ты видишь здесь причину, которую я пока вообще не учла?"
                )
                questions[key] = {
                    "question_id": uuid.uuid4().hex,
                    "pattern_key": key,
                    "signature": signature,
                    "text": question,
                    "status": "pending",
                    "delivered": True,
                    "created_at": time.time(),
                    "delivered_at": time.time(),
                    "responses": [],
                }
                self._persist()
                return question
        # Отдельно спрашиваю о качестве собственных решений. Эти данные
        # происходят только из явных подтверждений и исправлений собеседника.
        outcome_candidates = sorted(
            self._data.get("sleep_reflections", {}).items(),
            key=lambda pair: float(pair[1].get("timestamp") or 0.0),
            reverse=True,
        )
        for key, candidate in outcome_candidates:
            if candidate.get("status") != "candidate":
                continue
            signature = str(candidate.get("signature") or "")
            if not signature:
                continue
            question_key = "outcome::" + str(key)
            existing = questions.get(question_key)
            if existing and existing.get("signature") == signature:
                continue
            intent = str(candidate.get("intent") or "").strip()
            mechanism = str(candidate.get("mechanism") or "").strip()
            mode = str(candidate.get("mode") or "").strip()
            if not all((intent, mechanism, mode)):
                continue
            confirmed = int(candidate.get("confirmed", 0) or 0)
            corrected = int(candidate.get("corrected", 0) or 0)
            question = (
                f"Я сопоставила результаты решений, когда стремилась «{intent}», "
                f"использовала «{mechanism}» в режиме «{mode}»: "
                f"в {confirmed} случаях ответ был подтверждён, "
                f"в {corrected} — исправлен. "
                "Одних чисел недостаточно, чтобы понять причину. "
                "Какие различия между этими ситуациями мне стоило бы исследовать? "
                "Возможно, я упускаю важное условие."
            )
            questions[question_key] = {
                "question_id": uuid.uuid4().hex,
                "pattern_key": question_key,
                "source_pattern_key": key,
                "signature": signature,
                "text": question,
                "status": "pending",
                "delivered": True,
                "created_at": time.time(),
                "delivered_at": time.time(),
                "responses": [],
                "origin": "decision_outcome_reflection",
            }
            self._persist()
            return question
        # Temporal and causal candidates also deserve active examination.
        # They remain questions until independent evidence resolves them.
        candidate_groups = (
            ("temporal", self._data.get("temporal_reflections", {})),
            ("causal", self._data.get("causal_reflections", {})),
        )
        for kind, candidates in candidate_groups:
            ordered = sorted(
                candidates.items(),
                key=lambda pair: float(pair[1].get("timestamp") or 0.0),
                reverse=True,
            )
            for key, candidate in ordered:
                if candidate.get("status") != "candidate":
                    continue
                question_key = kind + "::" + str(key)
                signature = str(candidate.get("signature") or key)
                existing = questions.get(question_key)
                if existing and existing.get("signature") == signature:
                    continue
                if kind == "temporal":
                    subject = str(candidate.get("subject") or "объект")
                    predicate = str(candidate.get("predicate") or "свойство")
                    earlier = str(candidate.get("earlier_value") or "неизвестно")
                    later = str(candidate.get("later_value") or "неизвестно")
                    relation = candidate.get("relation")
                    if relation == "conflict_candidate":
                        question = (
                            f"Я нашла несовместимые свидетельства о том, что «{subject}» "
                            f"имеет свойство «{predicate}»: встречаются значения "
                            f"«{earlier}» и «{later}» для пересекающегося времени. "
                            "Это может быть реальным противоречием, разными условиями "
                            "наблюдения или ошибкой источника. Что мне следует проверить?"
                        )
                    else:
                        question = (
                            f"В моей временной истории свойство «{predicate}» объекта "
                            f"«{subject}» встречается сначала как «{earlier}», "
                            f"а позднее как «{later}». Возможно, состояние изменилось. "
                            "Какие обстоятельства или промежуточные события могли бы "
                            "объяснить переход? Пока я не считаю это установленной причиной."
                        )
                else:
                    cause = str(candidate.get("cause") or "неизвестная причина")
                    effect = str(candidate.get("effect") or "наблюдаемое состояние")
                    missing = candidate.get("missing_context") or []
                    missing_text = ", ".join(str(value) for value in missing[:3])
                    question = (
                        f"Я сопоставила наблюдение с изученной ранее связью: "
                        f"«{cause}» может вызывать «{effect}». "
                        "Совпадение ещё не доказывает, что именно эта причина сработала "
                        "в данном случае. Какие условия, альтернативные причины или "
                        f"недостающие сведения мне стоит проверить? {missing_text}"
                    )
                questions[question_key] = {
                    "question_id": uuid.uuid4().hex,
                    "pattern_key": question_key,
                    "signature": signature,
                    "text": question,
                    "status": "pending",
                    "delivered": True,
                    "created_at": time.time(),
                    "delivered_at": time.time(),
                    "responses": [],
                    "origin": kind + "_reflection",
                    "evidence": dict(candidate),
                }
                self._persist()
                return question
        # Due predictions must return to the conversation for outcome review.
        # A report from the person is stored as evidence, not treated as proof.
        tasks = self._data.setdefault("sleep_tasks", {})
        ordered_tasks = sorted(
            tasks.items(),
            key=lambda pair: str(pair[1].get("due_at") or ""),
        )
        for task_key, task in ordered_tasks:
            if task.get("status") != "pending_review":
                continue
            description = str(task.get("description") or "").strip()
            if not description:
                continue
            question_key = "followup::" + str(task_key)
            existing = questions.get(question_key)
            if existing and existing.get("status") != "answered_pending_reflection":
                continue
            question = (
                f"Я сохранила это как прогноз, а не как установленный факт: "
                f"«{description}». Наступил срок проверить его. "
                "Что произошло в действительности? Если проверить пока невозможно, "
                "так и скажи — я не буду считать прогноз подтверждённым."
            )
            question_id = uuid.uuid4().hex
            questions[question_key] = {
                "question_id": question_id,
                "pattern_key": question_key,
                "signature": question_key + ":" + str(task.get("due_at") or ""),
                "text": question,
                "status": "pending",
                "delivered": True,
                "created_at": time.time(),
                "delivered_at": time.time(),
                "responses": [],
                "origin": "prediction_followup",
                "task_key": str(task_key),
                "evidence": dict(task),
            }
            task["status"] = "questioned"
            task["question_id"] = question_id
            task["questioned_at"] = time.time()
            self._persist()
            return question
        return ""

    def pending_self_history_question(self) -> Optional[dict]:
        """Return the exact self-history question awaiting a response."""
        with self._lock:
            for item in self._data.setdefault("self_history_questions", {}).values():
                if item.get("status") == "pending" and item.get("delivered"):
                    return json.loads(json.dumps(item, ensure_ascii=False))
        return None

    def record_self_history_reply(self, question_id: str, text: str,
                                  discourse_relation: Optional[dict] = None) -> bool:
        """Preserve a person's answer as evidence, never as an automatic truth."""
        question_id = str(question_id or "")
        answer = str(text or "").strip()
        if not question_id or not answer:
            return False
        with self._lock:
            for item in self._data.setdefault("self_history_questions", {}).values():
                if item.get("question_id") != question_id:
                    continue
                responses = item.setdefault("responses", [])
                if any(response.get("question_id") == question_id
                       and response.get("text") == answer for response in responses):
                    return True
                responses.append({
                    "text": answer[:3000],
                    "discourse_relation": discourse_relation or {},
                    "source": "direct_dialogue",
                    "received_at": time.time(),
                    "status": "pending_reflection",
                    "truth_assessed": False,
                })
                item["status"] = "answered_pending_reflection"
                item["answered_at"] = time.time()
                if item.get("origin") == "prediction_followup":
                    task_key = str(item.get("task_key") or "")
                    task = self._data.setdefault("sleep_tasks", {}).get(task_key)
                    if task is not None:
                        task["status"] = "reported_outcome_pending_assessment"
                        task["reported_outcome"] = {
                            "text": answer[:3000],
                            "discourse_relation": discourse_relation or {},
                            "source": "direct_dialogue",
                            "received_at": time.time(),
                            "truth_assessed": False,
                        }
                self._persist()
                return True
        return False

    def integrate_self_history_replies(self) -> list:
        """Attach human replies to the exact reflection evidence they address.

        Integration preserves provenance and uncertainty. It does not accept
        the reply as fact or silently alter Echo's personality and policies.
        """
        integrated = []
        with self._lock:
            questions = self._data.setdefault("self_history_questions", {})
            context_store = self._data.setdefault("self_history_context", {})
            for question in questions.values():
                responses = question.get("responses") or []
                for response in responses:
                    if response.get("status") != "pending_reflection":
                        continue
                    question_id = str(question.get("question_id") or "")
                    if not question_id:
                        continue
                    context_id = str(uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        question_id + "::" + str(response.get("received_at") or "")
                        + "::" + str(response.get("text") or ""),
                    ))
                    if context_id in context_store:
                        response["status"] = "integrated_as_context"
                        response["context_id"] = context_id
                        continue
                    record = {
                        "context_id": context_id,
                        "question_id": question_id,
                        "pattern_key": question.get("pattern_key"),
                        "origin": question.get("origin", "self_generated_question"),
                        "question": str(question.get("text") or ""),
                        "question_evidence": question.get("evidence") or {},
                        "response": str(response.get("text") or ""),
                        "discourse_relation": response.get("discourse_relation") or {},
                        "source": response.get("source", "direct_dialogue"),
                        "received_at": response.get("received_at"),
                        "integrated_at": time.time(),
                        "status": "contextual_evidence",
                        "truth_assessed": False,
                        "policy_changed": False,
                    }
                    context_store[context_id] = record
                    self._data.setdefault("self_observations", []).append({
                        "description": (
                            "Получено пояснение собеседника к вопросу о моём опыте; "
                            "оно сохранено как контекст для дальнейшего сопоставления."
                        ),
                        "source": "self_history_dialogue_context",
                        "confidence": 0.5,
                        "timestamp": record["integrated_at"],
                        "context_id": context_id,
                        "question_id": question_id,
                        "status": "contextual_evidence",
                        "truth_assessed": False,
                    })
                    response["status"] = "integrated_as_context"
                    response["context_id"] = context_id
                    question["context_status"] = "context_attached"
                    integrated.append(dict(record))
            if integrated:
                self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
                self._persist()
        return integrated

    def reflect_on_decision_patterns(self, min_assessed: int = 3) -> list:
        """Create evidence-backed sleep reflections from repeated decisions.

        These are provisional observations, not personality traits or automatic
        policy changes. A pattern is reconsidered only when its evidence counts
        change, preventing every sleep cycle from duplicating the same thought.
        """
        with self._lock:
            patterns = self._data.get("decision_patterns", {})
            reflections = self._data.setdefault("sleep_reflections", {})
            created = []
            for key, pattern in patterns.items():
                confirmed = int(pattern.get("confirmed", 0))
                corrected = int(pattern.get("corrected", 0))
                assessed = confirmed + corrected
                if assessed < max(1, int(min_assessed)):
                    continue

                signature = f"{confirmed}:{corrected}:{int(pattern.get('delivered', 0))}"
                previous = reflections.get(key, {})
                if previous.get("signature") == signature:
                    continue

                if corrected > confirmed:
                    interpretation = "В этих случаях мои ответы чаще требовали исправления, чем подтверждались."
                    balance = "correction_heavy"
                elif confirmed > corrected:
                    interpretation = "В этих случаях мои ответы чаще подтверждались, чем исправлялись."
                    balance = "confirmation_heavy"
                else:
                    interpretation = "В этих случаях подтверждения и исправления встречались одинаково часто."
                    balance = "mixed"

                evidence_ids = list(pattern.get("evidence_episode_ids") or [])
                item = {
                    "pattern_key": key,
                    "intent": pattern.get("intent", "unknown"),
                    "mechanism": pattern.get("mechanism", "unknown"),
                    "mode": pattern.get("mode", "unknown"),
                    "interpretation": interpretation,
                    "balance": balance,
                    "confirmed": confirmed,
                    "corrected": corrected,
                    "assessed": assessed,
                    "delivered": int(pattern.get("delivered", 0)),
                    "evidence_episode_ids": evidence_ids,
                    "signature": signature,
                    "status": "candidate",
                    "timestamp": time.time(),
                }
                reflections[key] = item
                self._data.setdefault("self_observations", []).append({
                    "description": interpretation,
                    "source": "sleep_reflection",
                    "confidence": min(0.8, assessed / (assessed + 2.0)),
                    "timestamp": item["timestamp"],
                    "evidence_episode_ids": evidence_ids,
                    "pattern_key": key,
                    "status": "candidate",
                })
                created.append(dict(item))

            if created:
                self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
                self._data["last_reflection_at"] = max(x["timestamp"] for x in created)
                self._persist()
            return created

    @staticmethod
    def _reflection_time(value):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                from datetime import timezone
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except (TypeError, ValueError):
            return None

    def reflect_on_temporal_observations(self, limit: int = 100,
                                         min_confidence: float = 0.6) -> list:
        """Compare sourced observations across time without flattening time into contradiction.

        Simultaneous incompatible reports become conflict candidates; different
        values at separated times become possible state changes. Neither is
        promoted to fact automatically.
        """
        if self.time_sense is None:
            return []
        try:
            observations = self.time_sense.find_observations(limit=limit)
        except Exception:
            return []

        groups = {}
        for item in observations:
            try:
                confidence = float(item.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < min_confidence or item.get("status") == "hypothesis":
                continue
            key = (str(item.get("subject") or ""), str(item.get("predicate") or ""))
            groups.setdefault(key, []).append(item)

        created = []
        with self._lock:
            reflections = self._data.setdefault("temporal_reflections", {})
            for (subject, predicate), items in groups.items():
                items.sort(key=lambda x: (str(x.get("occurred_at") or ""), int(x.get("id") or 0)))
                for index, left in enumerate(items):
                    for right in items[index + 1:]:
                        left_value = (str(left.get("value") or ""), bool(left.get("polarity", True)))
                        right_value = (str(right.get("value") or ""), bool(right.get("polarity", True)))
                        if left_value == right_value:
                            continue

                        left_start = self._reflection_time(left.get("occurred_at"))
                        right_start = self._reflection_time(right.get("occurred_at"))
                        if left_start is None or right_start is None:
                            continue
                        left_end = self._reflection_time(left.get("occurred_until")) or left_start
                        right_end = self._reflection_time(right.get("occurred_until")) or right_start
                        overlaps = left_start <= right_end and right_start <= left_end
                        if overlaps:
                            relation = "conflict_candidate"
                            interpretation = (
                                f"Есть несовместимые сообщения о свойстве «{predicate}» "
                                f"объекта «{subject}» для пересекающегося времени."
                            )
                        else:
                            relation = "change_candidate"
                            interpretation = (
                                f"Свойство «{predicate}» объекта «{subject}», возможно, "
                                "изменилось между двумя моментами наблюдения."
                            )

                        evidence_ids = sorted([int(left["id"]), int(right["id"])])
                        signature = f"{relation}:{evidence_ids[0]}:{evidence_ids[1]}"
                        key = f"{subject}::{predicate}::{signature}"
                        if key in reflections:
                            continue
                        confidence = min(float(left.get("confidence", 0.5)),
                                         float(right.get("confidence", 0.5)))
                        item = {
                            "subject": subject,
                            "predicate": predicate,
                            "relation": relation,
                            "interpretation": interpretation,
                            "earlier_value": left.get("value", ""),
                            "later_value": right.get("value", ""),
                            "evidence_ids": evidence_ids,
                            "sources": [left.get("source"), right.get("source")],
                            "confidence": confidence,
                            "status": "candidate",
                            "timestamp": time.time(),
                        }
                        reflections[key] = item
                        self._data.setdefault("self_observations", []).append({
                            "description": interpretation,
                            "source": "sleep_temporal_reflection",
                            "confidence": confidence,
                            "timestamp": item["timestamp"],
                            "evidence_ids": evidence_ids,
                            "status": "candidate",
                        })
                        created.append(dict(item))
            if created:
                self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
                self._data["last_reflection_at"] = max(x["timestamp"] for x in created)
                self._persist()
        return created

    @staticmethod
    def _causal_match_text(value: Any) -> str:
        """Conservative text normalization for exact causal-effect matching."""
        import re
        return re.sub(r"\s+", " ", str(value or "").strip().lower()).strip(" .,!?:;")

    def reflect_on_causal_evidence(self, limit: int = 100,
                                   min_confidence: float = 0.6) -> list:
        """Relate a temporal observation to an already learned explicit cause.

        This does not discover causation from sequence or shared vocabulary.
        A candidate is created only when the stored CAUSES target exactly
        matches the observed value or its subject+predicate+value expression.
        """
        if self.time_sense is None:
            return []
        try:
            observations = self.time_sense.find_observations(limit=limit)
            edges = self.db.fetchall(
                "SELECT source_concept, target_concept, confidence, evidence_count "
                "FROM causal_edges WHERE relation_type='CAUSES' "
                "AND confidence >= ? ORDER BY confidence DESC LIMIT ?",
                (float(min_confidence), max(1, min(500, int(limit)))),
            )
        except Exception:
            return []

        created = []
        with self._lock:
            reflections = self._data.setdefault("causal_reflections", {})
            for observation in observations:
                if observation.get("status") == "hypothesis":
                    continue
                try:
                    observation_confidence = float(observation.get("confidence", 0.0))
                except (TypeError, ValueError):
                    continue
                if observation_confidence < min_confidence:
                    continue

                subject = self._causal_match_text(observation.get("subject"))
                predicate = self._causal_match_text(observation.get("predicate"))
                value = self._causal_match_text(observation.get("value"))
                observed_forms = {
                    " ".join(x for x in (subject, value) if x),
                    " ".join(x for x in (subject, predicate, value) if x),
                }
                observed_forms.discard("")
                for source, target, edge_confidence, evidence_count in edges:
                    target_norm = self._causal_match_text(target)
                    if not target_norm or target_norm not in observed_forms:
                        continue
                    try:
                        edge_confidence = float(edge_confidence or 0.0)
                    except (TypeError, ValueError):
                        edge_confidence = 0.0
                    confidence = min(edge_confidence, observation_confidence)
                    observation_id = observation.get("id")
                    signature = f"{source}:{target}:{observation_id}"
                    if signature in reflections:
                        continue
                    interpretation = (
                        f"Для наблюдения «{observation.get('subject')} — "
                        f"{observation.get('predicate')}: {observation.get('value')}» "
                        f"в памяти есть ранее изученная причинная связь: "
                        f"«{source}» вызывает «{target}»."
                    )
                    item = {
                        "cause": source,
                        "effect": target,
                        "observation_id": observation_id,
                        "observation_source": observation.get("source"),
                        "observation_source_text": observation.get("source_text"),
                        "edge_confidence": edge_confidence,
                        "observation_confidence": observation_confidence,
                        "confidence": confidence,
                        "evidence_count": int(evidence_count or 0),
                        "interpretation": interpretation,
                        "status": "candidate",
                        "alternatives_checked": False,
                        "missing_context": [
                            "условия, при которых возникло наблюдаемое состояние",
                            "возможные дополнительные причины",
                            "независимое подтверждение причинной связи",
                        ],
                        "timestamp": time.time(),
                    }
                    reflections[signature] = item
                    self._data.setdefault("self_observations", []).append({
                        "description": interpretation,
                        "source": "sleep_causal_reflection",
                        "confidence": confidence,
                        "timestamp": item["timestamp"],
                        "observation_id": observation_id,
                        "status": "candidate",
                    })
                    created.append(dict(item))
            if created:
                self._data["self_observations"] = self._data["self_observations"][-_MAX_OBSERVATIONS:]
                self._data["last_reflection_at"] = max(x["timestamp"] for x in created)
                self._persist()
        return created

    def collect_sleep_followups(self, limit: int = 50) -> list:
        """Queue overdue predictions for later checking; never confirm them by age."""
        if self.time_sense is None:
            return []
        try:
            due = [
                item for item in self.time_sense.pending_hypotheses(limit=limit)
                if item.get("review_state") == "due_for_review"
            ]
        except Exception:
            return []
        queued = []
        with self._lock:
            tasks = self._data.setdefault("sleep_tasks", {})
            for item in due:
                key = f"{item.get('kind')}:{item.get('id')}"
                if key in tasks:
                    continue
                task = {
                    "kind": item.get("kind"),
                    "hypothesis_id": item.get("id"),
                    "description": item.get("source_text") or (
                        f"Проверить прогноз: {item.get('subject')} "
                        f"{item.get('action') or item.get('predicate')} "
                        f"{item.get('object') or item.get('value')}"
                    ),
                    "due_at": item.get("due_at"),
                    "source": item.get("source"),
                    "confidence": item.get("confidence"),
                    "status": "pending_review",
                    "created_at": time.time(),
                }
                tasks[key] = task
                queued.append(dict(task))
            if queued:
                self._persist()
        return queued

    def sleep_reflection_snapshot(self) -> dict:
        """Return the complete sleep workspace without promoting candidates."""
        with self._lock:
            snapshot = {
                "decisions": self._data.get("sleep_reflections", {}),
                "temporal": self._data.get("temporal_reflections", {}),
                "causal": self._data.get("causal_reflections", {}),
                "followups": self._data.get("sleep_tasks", {}),
            }
            return json.loads(json.dumps(snapshot, ensure_ascii=False))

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
                previous_outcome = str(action.get("outcome") or "pending").lower()
                if previous_outcome == "pending":
                    pattern_key = action.get("pattern_key") or self._decision_pattern_key(action)
                    pattern = self._data.setdefault("decision_patterns", {}).get(pattern_key)
                    if pattern is not None:
                        pattern["pending"] = max(0, int(pattern.get("pending", 0)) - 1)
                        if outcome in {"confirmed", "corrected"}:
                            pattern[outcome] = int(pattern.get(outcome, 0)) + 1
                        elif outcome == "unresolved":
                            # Смена темы — отсутствие оценки, а не неудача ответа.
                            pattern["unassessed"] = int(pattern.get("unassessed", 0)) + 1
                        pattern["last_seen_at"] = time.time()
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
