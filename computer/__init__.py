"""Общий, закрытый по умолчанию интерфейс взаимодействия Эхо с компьютером.

На текущем этапе пакет описывает навыки и действия, но не управляет ОС.
"""
from .interaction import (
    ActionKind,
    ActionStep,
    ComputerInteraction,
    ExecutionPolicy,
    SemanticDemonstrationParser,
    SemanticOperation,
    SemanticOperationKind,
    Observation,
    Skill,
    SkillStatus,
)

__all__ = [
    "ActionKind",
    "ActionStep",
    "ComputerInteraction",
    "ExecutionPolicy",
    "SemanticDemonstrationParser",
    "SemanticOperation",
    "SemanticOperationKind",
    "Observation",
    "Skill",
    "SkillStatus",
]
