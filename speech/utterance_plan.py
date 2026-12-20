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



def realize_dialogue_statement(
    rendered: List[str],
    strategy: str = "",
    dialogue_link: Dict[str, Any] = None,
) -> str:
    """Собирает произнесение из уже разобранных смысловых единиц.

    Шаблон задаёт речевую функцию и порядок частей, но не содержание:
    каждое утверждение должно быть получено семантическим анализатором.
    """
    parts = []
    seen = set()
    for value in rendered or []:
        phrase = str(value or "").strip().rstrip(".!?; ")
        key = phrase.casefold()
        if phrase and key not in seen:
            seen.add(key)
            parts.append(phrase)
        if len(parts) >= 3:
            break
    if not parts:
        return ""

    link = dialogue_link if isinstance(dialogue_link, dict) else {}
    if link.get("kind") == "answer_to_echo_question":
        if len(parts) == 1:
            return f"Это отвечает на мой предыдущий вопрос: {parts[0]}."
        return (
            "Это отвечает на мой предыдущий вопрос. "
            + " ".join(
                (f"Ещё ты добавляешь: {part}." if index else f"Ты говоришь: {part}.")
                for index, part in enumerate(parts)
            )
        )

    if len(parts) > 1:
        return (
            "В твоей реплике я выделила несколько мыслей: "
            + " ".join(
                (f"Кроме того, {part[0].lower() + part[1:] if len(part) > 1 else part}."
                 if index else f"{part}.")
                for index, part in enumerate(parts)
            )
        )

    statement = parts[0]
    if strategy == "align":
        return f"Я поняла твою мысль так: {statement}."
    if strategy == "acknowledge":
        return f"Поняла: {statement}."
    return statement + "."
