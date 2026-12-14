"""Безопасный фундамент обучения действиям в цифровой среде.

Важно: здесь намеренно нет адаптера ОС, отправки клавиш, управления мышью,
запуска процессов, чтения экрана или файлов. Модуль может описывать,
разбирать и хранить демонстрации, но не может выполнить их.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Iterable, List, Optional, Tuple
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

    def __init__(self, policy: Optional[ExecutionPolicy] = None):
        self.policy = policy or ExecutionPolicy()
        self.skills: Dict[str, Skill] = {}
        self.observations: List[Observation] = []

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
        return skill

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
