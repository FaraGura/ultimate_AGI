"""Безопасный фундамент обучения действиям в цифровой среде.

Важно: здесь намеренно нет адаптера ОС, отправки клавиш, управления мышью,
запуска процессов, чтения экрана или файлов. Модуль может описывать,
разбирать и хранить демонстрации, но не может выполнить их.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Iterable, List, Optional, Tuple
import json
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
    CREATE_DOCUMENT = "create_document"
    READ_VISIBLE_TEXT = "read_visible_text"


class SemanticOperationKind(str, Enum):
    """Смысловые операции, получаемые из явных шагов демонстрации."""
    OPEN_WORKSPACE = "open_workspace"
    CREATE_ARTIFACT = "create_artifact"
    CREATE_AND_SAVE_ARTIFACT = "create_and_save_artifact"
    ENTER_CONTENT = "enter_content"
    SAVE_ARTIFACT = "save_artifact"
    VERIFY_RESULT = "verify_result"
    INTERACT_WITH_CONTROL = "interact_with_control"
    WAIT_FOR_CONDITION = "wait_for_condition"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SemanticOperation:
    """Смысл операции с указанием исходных шагов и проверяемого результата."""
    kind: SemanticOperationKind
    target: str = ""
    parameters: Dict[str, str] = field(default_factory=dict)
    source_step_indices: Tuple[int, ...] = ()
    preconditions: Tuple[str, ...] = ()
    expected_result: str = ""
    verification: str = ""
    confidence: float = 0.0


class SemanticDemonstrationParser:
    """Структурно переводит явные шаги в смысловые операции без догадок о UI."""

    _MAPPING = {
        ActionKind.OPEN_APPLICATION: SemanticOperationKind.OPEN_WORKSPACE,
        ActionKind.FOCUS_WINDOW: SemanticOperationKind.OPEN_WORKSPACE,
        ActionKind.CREATE_DOCUMENT: SemanticOperationKind.CREATE_ARTIFACT,
        ActionKind.TYPE_TEXT: SemanticOperationKind.ENTER_CONTENT,
        ActionKind.SAVE_FILE: SemanticOperationKind.SAVE_ARTIFACT,
        ActionKind.WAIT_FOR_STATE: SemanticOperationKind.WAIT_FOR_CONDITION,
        ActionKind.READ_VISIBLE_TEXT: SemanticOperationKind.VERIFY_RESULT,
        ActionKind.CLICK: SemanticOperationKind.INTERACT_WITH_CONTROL,
        ActionKind.PRESS_KEY: SemanticOperationKind.INTERACT_WITH_CONTROL,
        ActionKind.SCROLL: SemanticOperationKind.INTERACT_WITH_CONTROL,
    }

    @classmethod
    def parse(cls, steps: Iterable["ActionStep"]) -> List[SemanticOperation]:
        steps = list(steps)
        operations = []
        index = 0
        while index < len(steps):
            step = steps[index]
            # Связка «создать документ -> заполнить -> сохранить» — одна
            # пользовательская задача, но исходные шаги остаются адресуемыми.
            if step.kind == ActionKind.CREATE_DOCUMENT:
                indices = [index]
                content_step = None
                save_step = None
                cursor = index + 1
                if cursor < len(steps) and steps[cursor].kind == ActionKind.TYPE_TEXT:
                    content_step = steps[cursor]
                    indices.append(cursor)
                    cursor += 1
                if cursor < len(steps) and steps[cursor].kind == ActionKind.SAVE_FILE:
                    save_step = steps[cursor]
                    indices.append(cursor)
                    cursor += 1
                if save_step is not None:
                    expected = (save_step.expected_state or "").strip()
                    parameters = {}
                    if content_step is not None:
                        parameters["content"] = content_step.value
                    if save_step.value:
                        parameters["file_name"] = save_step.value
                    operations.append(SemanticOperation(
                        kind=SemanticOperationKind.CREATE_AND_SAVE_ARTIFACT,
                        target=save_step.target or step.target,
                        parameters=parameters,
                        source_step_indices=tuple(indices),
                        expected_result=expected or "Документ сохранён",
                        verification=expected or "Проверить наличие файла и его содержимое",
                        confidence=0.95,
                    ))
                    index = cursor
                    continue

            kind = cls._MAPPING.get(step.kind, SemanticOperationKind.UNKNOWN)
            expected = (step.expected_state or "").strip()
            verification = expected if expected else (
                "Требуется отдельное наблюдение результата"
                if kind in (SemanticOperationKind.SAVE_ARTIFACT,
                            SemanticOperationKind.CREATE_ARTIFACT,
                            SemanticOperationKind.VERIFY_RESULT)
                else ""
            )
            parameters = {}
            if step.value:
                parameters["value"] = step.value
            if step.rationale:
                parameters["rationale"] = step.rationale
            operations.append(SemanticOperation(
                kind=kind,
                target=step.target,
                parameters=parameters,
                source_step_indices=(index,),
                preconditions=(),
                expected_result=expected,
                verification=verification,
                confidence=0.9 if kind != SemanticOperationKind.UNKNOWN else 0.0,
            ))
            index += 1
        return operations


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
    semantic_operations: List[SemanticOperation] = field(default_factory=list)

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
            "semantic_operations": [
                {"kind": operation.kind.value, "target": operation.target,
                 "parameters": operation.parameters,
                 "source_step_indices": list(operation.source_step_indices),
                 "preconditions": list(operation.preconditions),
                 "expected_result": operation.expected_result,
                 "verification": operation.verification,
                 "confidence": operation.confidence}
                for operation in skill.semantic_operations
            ],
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
                    semantic_operations=[
                        SemanticOperation(
                            kind=SemanticOperationKind(item["kind"]),
                            target=item.get("target", ""),
                            parameters=item.get("parameters", {}),
                            source_step_indices=tuple(item.get("source_step_indices", [])),
                            preconditions=tuple(item.get("preconditions", [])),
                            expected_result=item.get("expected_result", ""),
                            verification=item.get("verification", ""),
                            confidence=float(item.get("confidence", 0.0)),
                        )
                        for item in data.get("semantic_operations", [])
                    ],
                )
                if not skill.semantic_operations:
                    # Старые записи автоматически получают производный план
                    # без изменения исходной демонстрации.
                    skill.semantic_operations = SemanticDemonstrationParser.parse(skill.steps)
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
        skill.semantic_operations = SemanticDemonstrationParser.parse(skill.steps)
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
            "semantic_operations": [
                {
                    "kind": operation.kind.value,
                    "target": operation.target,
                    "parameters": dict(operation.parameters),
                    "source_step_indices": list(operation.source_step_indices),
                    "preconditions": list(operation.preconditions),
                    "expected_result": operation.expected_result,
                    "verification": operation.verification,
                    "confidence": operation.confidence,
                }
                for operation in skill.semantic_operations
            ],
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
