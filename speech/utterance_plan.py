"""Структурный план содержания одной речевой реплики."""

from typing import Any, Dict, List


def _records(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def build_utterance_plan(thought: Dict[str, Any], strategy: str = "") -> Dict[str, Any]:
    """Преобразует подготовленную мысль в упорядоченные смысловые единицы.

    Модуль не создаёт утверждений и не формулирует фразы. Он сохраняет
    происхождение содержания, чтобы речевая реализация работала с единицами,
    а не повторно разбирала внутреннюю структуру произвольного словаря.
    """
    source = thought if isinstance(thought, dict) else {}
    units: List[Dict[str, Any]] = []

    for kind, field in (
        ("disagreement", "disagreements"),
        ("inference", "derived_conclusions"),
    ):
        for item in _records(source.get(field)):
            units.append({
                "kind": kind,
                "content": dict(item),
                "origin": field,
            })

    seen = set()
    for item in _records(source.get("propositions")):
        subject = str(item.get("subject") or "").strip()
        relation = str(item.get("relation") or "").strip()
        target = str(item.get("target") or "").strip()
        if not subject or not relation or not target:
            continue
        negated = bool(item.get("negated", False))
        key = (subject.casefold(), relation.casefold(), target.casefold(), negated)
        if key in seen:
            continue
        seen.add(key)
        units.append({
            "kind": "proposition",
            "content": {
                "subject": subject,
                "relation": relation,
                "target": target,
                "negated": negated,
                "source": str(item.get("source") or "response_thought"),
            },
            "origin": "response_thought",
        })

    return {
        "version": 1,
        "strategy": str(strategy or ""),
        "source": "response_thought",
        "units": units,
        "content_invented": False,
    }
