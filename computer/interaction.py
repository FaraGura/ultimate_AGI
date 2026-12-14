"""Безопасный фундамент обучения действиям в цифровой среде.

Важно: здесь намеренно нет адаптера ОС, отправки клавиш, управления мышью,
запуска процессов, чтения экрана или файлов. Модуль может описывать,
разбирать и хранить демонстрации, но не может выполнить их.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Iterable, List, Optional, Tuple
import json
import sqlite3
import time
import uuid


class ActionKind(str, Enum):
    """Символьные действия — описание навыка, не исполняемые команды."""
    OPEN_APPLICATION = "open_application"
    FOCUS_WINDOW = "focus_window"
    CLICK = "click"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    SCROLL = "scroll"
    WAIT_FOR_STATE = "wait_for_state"
    SAVE_FILE = "save_file"
    READ_VISIBLE_TEXT = "read_visible_text"


class SkillStatus(str, Enum):
    DRAFT = "draft"
    DEMONSTRATED = "demonstrated"
    REVIEWED = "reviewed"
    VERIFIED = "verified"
    DISABLED = "disabled"


@dataclass(frozen=True)
class Observation:
    """Сведения о состоянии среды, полученные из доверенного источника."""
    description: str
    source: str = "human_description"
    observed_at: float = field(default_factory=time.time)
    state: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionStep:
    """Один смысловой шаг демонстрации."""
    kind: ActionKind
    target: str = ""
    value: str = ""
    expected_state: str = ""
    rationale: str = ""


@dataclass
class Skill:
    """Переносимое описание навыка с происхождением и проверяемым результатом."""
    name: str
    goal: str
    steps: List[ActionStep]
    success_criteria: List[str]
    prerequisites: List[str] = field(default_factory=list)
    provenance: str = "human_demonstration"
    status: SkillStatus = SkillStatus.DRAFT
    confidence: float = 0.0
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    skill_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def validate(self) -> Tuple[bool, List[str]]:
        errors = []
        if not self.name.strip():
            errors.append("empty_skill_name")
        if not self.goal.strip():
            errors.append("empty_skill_goal")
        if not self.steps:
            errors.append("skill_has_no_steps")
        if not self.success_criteria:
            errors.append("skill_has_no_success_criteria")
        if not 0.0 <= float(self.confidence) <= 1.0:
            errors.append("confidence_out_of_range")
        for index, step in enumerate(self.steps):
            if not isinstance(step.kind, ActionKind):
                errors.append("invalid_action_kind_at_%d" % index)
            if step.kind in (ActionKind.CLICK, ActionKind.FOCUS_WINDOW) and not step.target:
                errors.append("missing_target_at_%d" % index)
            if step.kind == ActionKind.TYPE_TEXT and not step.value:
                errors.append("empty_text_at_%d" % index)
        return not errors, errors

    def record_outcome(self, success: bool) -> None:
        """Учитывает только явно переданный результат; не запускает действие."""
        self.attempts += 1
        if success:
            self.successes += 1
        else:
            self.failures += 1
        self.confidence = round(self.successes / self.attempts, 3)
        self.updated_at = time.time()
        if self.attempts >= 3 and self.successes == self.attempts:
            self.status = SkillStatus.VERIFIED
        elif self.status == SkillStatus.VERIFIED and not success:
            self.status = SkillStatus.REVIEWED


@dataclass(frozen=True)
class ExecutionPolicy:
    """Политика исполнения. Сейчас любое исполнение запрещено без исключений."""
    enabled: bool = False

    def permits(self, step: ActionStep) -> bool:
        return False


class ComputerInteraction:
    """Приём демонстраций и каталог навыков без доступа к управлению ОС."""

    def __init__(self, db=None, time_sense=None, policy: Optional[ExecutionPolicy] = None):
        self.db = db
        self.time_sense = time_sense
        self.policy = policy or ExecutionPolicy()
        self.skills: Dict[str, Skill] = {}
        self.observations: List[Observation] = []
        if self.db is not None:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS computer_skills (
                       skill_id TEXT PRIMARY KEY,
                       name TEXT NOT NULL,
                       goal TEXT NOT NULL,
                       payload TEXT NOT NULL,
                       status TEXT NOT NULL,
                       confidence REAL NOT NULL DEFAULT 0.0,
                       created_at REAL NOT NULL,
                       updated_at REAL NOT NULL
                   )"""
            )
            self._load_skills()

    @staticmethod
    def _serialize_skill(skill: Skill) -> str:
        return json.dumps({
            "name": skill.name,
            "goal": skill.goal,
            "steps": [
                {"kind": step.kind.value, "target": step.target, "value": step.value,
                 "expected_state": step.expected_state, "rationale": step.rationale}
                for step in skill.steps
            ],
            "success_criteria": skill.success_criteria,
            "prerequisites": skill.prerequisites,
            "provenance": skill.provenance,
            "status": skill.status.value,
            "confidence": skill.confidence,
            "attempts": skill.attempts,
            "successes": skill.successes,
            "failures": skill.failures,
            "created_at": skill.created_at,
            "updated_at": skill.updated_at,
        }, ensure_ascii=False)

    def _persist_skill(self, skill: Skill) -> None:
        if self.db is None:
            return
        self.db.execute(
            """INSERT INTO computer_skills
               (skill_id, name, goal, payload, status, confidence, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(skill_id) DO UPDATE SET
                   name=excluded.name, goal=excluded.goal, payload=excluded.payload,
                   status=excluded.status, confidence=excluded.confidence,
                   updated_at=excluded.updated_at""",
            (skill.skill_id, skill.name, skill.goal, self._serialize_skill(skill),
             skill.status.value, skill.confidence, skill.created_at, skill.updated_at),
        )

    def _load_skills(self) -> None:
        rows = self.db.fetchall(
            "SELECT skill_id, payload FROM computer_skills ORDER BY updated_at DESC"
        )
        for skill_id, payload in rows:
            try:
                data = json.loads(payload)
                steps = [
                    ActionStep(
                        kind=ActionKind(item["kind"]),
                        target=item.get("target", ""),
                        value=item.get("value", ""),
                        expected_state=item.get("expected_state", ""),
                        rationale=item.get("rationale", ""),
                    )
                    for item in data.get("steps", [])
                ]
                skill = Skill(
                    name=data["name"], goal=data["goal"], steps=steps,
                    success_criteria=data.get("success_criteria", []),
                    prerequisites=data.get("prerequisites", []),
                    provenance=data.get("provenance", "unknown"),
                    status=SkillStatus(data.get("status", SkillStatus.DRAFT.value)),
                    confidence=float(data.get("confidence", 0.0)),
                    attempts=int(data.get("attempts", 0)),
                    successes=int(data.get("successes", 0)),
                    failures=int(data.get("failures", 0)),
                    created_at=float(data.get("created_at", time.time())),
                    updated_at=float(data.get("updated_at", time.time())),
                    skill_id=skill_id,
                )
                valid, _ = skill.validate()
                if valid:
                    self.skills[skill_id] = skill
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                # Повреждённая запись не должна останавливать запуск ядра.
                continue

    def observe(self, observation: Observation) -> None:
        if not isinstance(observation, Observation):
            raise TypeError("observation must be an Observation")
        self.observations.append(observation)

    def learn_demonstration(
        self,
        name: str,
        goal: str,
        steps: Iterable[ActionStep],
        success_criteria: Iterable[str],
        prerequisites: Optional[Iterable[str]] = None,
        provenance: str = "human_demonstration",
    ) -> Skill:
        """Создаёт черновик навыка из описанной человеком демонстрации."""
        skill = Skill(
            name=name.strip(),
            goal=goal.strip(),
            steps=list(steps),
            success_criteria=[x.strip() for x in success_criteria if x and x.strip()],
            prerequisites=[x.strip() for x in (prerequisites or []) if x and x.strip()],
            provenance=provenance,
            status=SkillStatus.DEMONSTRATED,
        )
        valid, errors = skill.validate()
        if not valid:
            raise ValueError("invalid_skill: " + ", ".join(errors))
        self.skills[skill.skill_id] = skill
        self._persist_skill(skill)
        if self.time_sense is not None:
            try:
                self.time_sense.record_occurrence(
                    subject="echo", action="learned_computer_skill", object=skill.name,
                    source="computer_skill_learning", confidence=1.0, status="observed",
                    source_text=skill.skill_id,
                )
            except Exception:
                pass
        return skill

    def record_outcome(self, skill_id: str, success: bool) -> bool:
        """Сохраняет результат контролируемой попытки; действие не запускает."""
        skill = self.get_skill(skill_id)
        if skill is None:
            return False
        skill.record_outcome(bool(success))
        self._persist_skill(skill)
        if self.time_sense is not None:
            try:
                self.time_sense.record_occurrence(
                    subject="echo", action="computer_skill_attempt",
                    object=skill.name + (":success" if success else ":failure"),
                    source="computer_skill_feedback", confidence=1.0,
                    status="observed", source_text=skill.skill_id,
                )
            except Exception:
                pass
        return True

    def get_skill(self, skill_id: str) -> Optional[Skill]:
        return self.skills.get(skill_id)

    def list_skills(self) -> List[Skill]:
        return sorted(self.skills.values(), key=lambda item: item.updated_at, reverse=True)

    def propose(self, skill_id: str) -> Dict[str, object]:
        """Возвращает план для проверки человеком; это не запуск плана."""
        skill = self.get_skill(skill_id)
        if skill is None:
            return {"status": "not_found", "steps": []}
        valid, errors = skill.validate()
        if not valid:
            return {"status": "invalid", "errors": errors, "steps": []}
        return {
            "status": "proposal_only",
            "execution_permitted": False,
            "skill_id": skill.skill_id,
            "goal": skill.goal,
            "steps": [
                {
                    "kind": step.kind.value,
                    "target": step.target,
                    "value": step.value,
                    "expected_state": step.expected_state,
                    "rationale": step.rationale,
                }
                for step in skill.steps
            ],
            "success_criteria": list(skill.success_criteria),
            "provenance": skill.provenance,
            "confidence": skill.confidence,
        }

    def execute(self, skill_id: str) -> Dict[str, object]:
        """Явный предохранитель: исполнитель намеренно отсутствует."""
        if self.get_skill(skill_id) is None:
            return {"status": "not_found", "executed": False}
        return {
            "status": "blocked",
            "executed": False,
            "reason": "computer_execution_is_not_implemented",
        }
