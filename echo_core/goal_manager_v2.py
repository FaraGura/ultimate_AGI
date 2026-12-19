# echo_core/goal_manager_v2.py
"""
Goal Manager v2.0 — динамическое целеполагание.
Порождает цели на основе любопытства, противоречий, пробелов в знаниях.
"""
from typing import Dict, List, Optional
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime, timezone
import json
from utils.utils_logger import get_logger


class GoalType(Enum):
    CURIOSITY = "curiosity"
    CONTRADICTION = "contradiction"
    KNOWLEDGE_GAP = "knowledge_gap"
    USER_REQUEST = "user_request"
    CONSOLIDATION = "consolidation"
    EXPLORATION = "exploration"


@dataclass
class Goal:
    goal_id: int
    description: str
    goal_type: GoalType
    priority: float = 0.5
    active: bool = True
    created_at: str = ""
    progress: float = 0.0
    metadata: Dict = field(default_factory=dict)


class GoalManagerV2:
    def __init__(self, causal_graph, attention_system=None, concept_formation=None, db=None):
        self.causal = causal_graph
        self.attention = attention_system
        self.concept_formation = concept_formation
        self.db = db
        self.logger = get_logger("GoalManagerV2")
        self.goals: List[Goal] = []
        self._id_counter = 0
        self._load_goals()
        self._register_default_goals()

    def _load_goals(self):
        """Restore goals across restarts; a goal is not just an in-memory label."""
        if self.db is None:
            return
        try:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS echo_goals (
                       goal_id INTEGER PRIMARY KEY,
                       description TEXT NOT NULL,
                       goal_type TEXT NOT NULL,
                       priority REAL NOT NULL DEFAULT 0.5,
                       active INTEGER NOT NULL DEFAULT 1,
                       created_at TEXT NOT NULL,
                       progress REAL NOT NULL DEFAULT 0.0,
                       metadata_json TEXT NOT NULL DEFAULT '{}'
                   )"""
            )
            rows = self.db.fetchall(
                "SELECT goal_id, description, goal_type, priority, active, "
                "created_at, progress, metadata_json FROM echo_goals ORDER BY goal_id"
            )
            for row in rows:
                try:
                    metadata = json.loads(row[7] or "{}")
                    if not isinstance(metadata, dict):
                        metadata = {}
                    self.goals.append(Goal(
                        goal_id=int(row[0]),
                        description=str(row[1]),
                        goal_type=GoalType(str(row[2])),
                        priority=max(0.0, min(1.0, float(row[3]))),
                        active=bool(row[4]),
                        created_at=str(row[5] or ""),
                        progress=max(0.0, min(1.0, float(row[6]))),
                        metadata=metadata,
                    ))
                except (TypeError, ValueError, json.JSONDecodeError):
                    self.logger.warning("Пропускаю повреждённую запись цели %r", row[0])
            self._id_counter = max((g.goal_id for g in self.goals), default=-1) + 1
        except Exception as exc:
            self.logger.error(f"Не удалось восстановить цели: {exc}")

    def _persist_goal(self, goal: Goal):
        if self.db is None:
            return
        self.db.execute(
            """INSERT INTO echo_goals
               (goal_id, description, goal_type, priority, active, created_at, progress, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(goal_id) DO UPDATE SET
                   description=excluded.description,
                   goal_type=excluded.goal_type,
                   priority=excluded.priority,
                   active=excluded.active,
                   progress=excluded.progress,
                   metadata_json=excluded.metadata_json""",
            (goal.goal_id, goal.description, goal.goal_type.value,
             goal.priority, int(goal.active), goal.created_at, goal.progress,
             json.dumps(goal.metadata or {}, ensure_ascii=False, sort_keys=True)),
        )

    def _register_default_goals(self):
        self.add_goal("Самосохранение и целостность", GoalType.USER_REQUEST, priority=1.0)
        self.add_goal("Обнаружение противоречий в знаниях", GoalType.CONTRADICTION, priority=0.8)
        self.add_goal("Поиск новых концептов", GoalType.CURIOSITY, priority=0.7)
        self.add_goal("Консолидация опыта в знания", GoalType.CONSOLIDATION, priority=0.5)

    def add_goal(self, description: str, goal_type: GoalType, priority: float = 0.5, metadata: Dict = None) -> int:
        description = str(description or "").strip()
        if not description:
            return -1
        # Repeated observations should strengthen/revise one active goal,
        # not create an endless stack of identical goals.
        for existing in self.goals:
            if existing.active and existing.goal_type == goal_type and existing.description.casefold() == description.casefold():
                existing.priority = max(existing.priority, max(0.0, min(1.0, float(priority))))
                if metadata:
                    existing.metadata.update(metadata)
                self._persist_goal(existing)
                return existing.goal_id
        g = Goal(
            goal_id=self._id_counter,
            description=description,
            goal_type=goal_type,
            priority=max(0.0, min(1.0, float(priority))),
            created_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            metadata=metadata or {},
        )
        self.goals.append(g)
        self._id_counter += 1
        self._persist_goal(g)
        return g.goal_id

    def get_active_goals(self) -> List[Goal]:
        return sorted(
            (g for g in self.goals if g.active),
            key=lambda g: (g.priority, g.created_at, g.goal_id),
            reverse=True,
        )

    def update_progress(self, goal_id: int, progress: float) -> bool:
        for goal in self.goals:
            if goal.goal_id == goal_id and goal.active:
                goal.progress = max(0.0, min(1.0, float(progress)))
                if goal.progress >= 1.0:
                    goal.active = False
                self._persist_goal(goal)
                return True
        return False

    def complete_goal(self, goal_id: int) -> bool:
        for goal in self.goals:
            if goal.goal_id == goal_id and goal.active:
                goal.progress = 1.0
                goal.active = False
                self._persist_goal(goal)
                return True
        return False

    def update_from_graph(self) -> List[Goal]:
        """
        Анализирует граф и порождает новые цели.
        """
        new_goals = []
        new_goals.extend(self._detect_knowledge_gaps())
        new_goals.extend(self._detect_curiosity_targets())
        return new_goals

    def _detect_knowledge_gaps(self) -> List[Goal]:
        """
        Находит концепты с малым количеством связей и создаёт цели на их изучение.
        """
        gaps = []
        edges = self.causal.get_edges()

        # Считаем связи для каждого концепта
        connection_counts: Dict[str, int] = {}
        for edge in edges:
            source = edge.get("source", "")
            target = edge.get("target", "")
            if source:
                connection_counts[source] = connection_counts.get(source, 0) + 1
            if target:
                connection_counts[target] = connection_counts.get(target, 0) + 1

        # Находим концепты с 1-2 связями
        for concept, count in connection_counts.items():
            if count <= 2 and len(concept) > 2:
                goal = self.add_goal(
                    f"Изучить концепт '{concept}' (связей: {count})",
                    GoalType.KNOWLEDGE_GAP,
                    priority=0.4 + 0.1 * (3 - count),
                    metadata={"concept": concept, "connection_count": count},
                )
                gaps.append(goal)

        return gaps

    def _detect_curiosity_targets(self) -> List[Goal]:
        """
        Находит необычные паттерны в графе и создаёт исследовательские цели.
        """
        targets = []
        edges = self.causal.get_edges()

        # Ищем концепты с необычными комбинациями связей
        concept_relations: Dict[str, set] = {}
        for edge in edges:
            source = edge.get("source", "")
            relation = edge.get("relation", "")
            if source and relation:
                if source not in concept_relations:
                    concept_relations[source] = set()
                concept_relations[source].add(relation)

        # Находим концепты с разнотипными связями (потенциально интересные)
        for concept, relations in concept_relations.items():
            if len(relations) >= 2:
                target = self.add_goal(
                    f"Исследовать связи концепта '{concept}'",
                    GoalType.CURIOSITY,
                    priority=0.3 + 0.05 * len(relations),
                    metadata={"concept": concept, "relations": list(relations)},
                )
                targets.append(target)

        return targets