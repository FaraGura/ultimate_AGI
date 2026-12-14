"""Общий, закрытый по умолчанию интерфейс взаимодействия Эхо с компьютером.

На текущем этапе пакет описывает навыки и действия, но не управляет ОС.
"""
from .interaction import (
    ActionKind,
    ActionStep,
    ComputerInteraction,
    ExecutionPolicy,
    Observation,
    Skill,
    SkillStatus,
)

__all__ = [
    "ActionKind",
    "ActionStep",
    "ComputerInteraction",
    "ExecutionPolicy",
    "Observation",
    "Skill",
    "SkillStatus",
]
