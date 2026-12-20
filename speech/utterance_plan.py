"""Структурный план содержания одной речевой реплики."""

from typing import Any, Dict, List


def _records(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def build_utterance_plan(
    thought: Dict[str, Any],
    strategy: str = "",
    dialogue_link: Dict[str, Any] = None,
    response_intent: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """Преобразует подготовленную мысль в упорядоченные смысловые единицы.

    Модуль не создаёт утверждений и не формулирует фразы. Он сохраняет
    происхождение содержания, чтобы речевая реализация работала с единицами,
    а не повторно разбирала внутреннюю структуру произвольного словаря.
    """
    source = thought if isinstance(thought, dict) else {}
    units: List[Dict[str, Any]] = []

    for kind, field in (
        ("disagreement", "disagreements"),
        ("agreement", "agreements"),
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

    link = dialogue_link if isinstance(dialogue_link, dict) else {}
    intent = response_intent if isinstance(response_intent, dict) else {}
    link_kind = str(link.get("kind") or "none")
    intent_kind = str(intent.get("kind") or "")
    if not intent_kind:
        intent_kind = (
            "answer_echo_question"
            if link_kind == "answer_to_echo_question"
            else "tentative_answer_echo_question"
            if link_kind == "possible_answer_to_echo_question"
            else "continue_shared_topic"
            if link_kind == "continues_echo_topic"
            else "ordinary_response"
        )

    return {
        "version": 2,
        "strategy": str(strategy or ""),
        "source": "response_thought",
        "dialogue_act": intent_kind,
        "dialogue_link": dict(link),
        "response_intent": dict(intent),
        "units": units,
        "content_invented": False,
    }



def realize_dialogue_statement(
    rendered: List[str],
    strategy: str = "",
    dialogue_link: Dict[str, Any] = None,
) -> str:
    """Собирает фразу из уже разобранных мыслей, не добавляя новых утверждений.

    Между независимыми пропозициями используется только нейтральная
    последовательность; причинные и условные связи должен дать сам разбор.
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

    if len(parts) == 1:
        return parts[0] + "."

    # Независимые мысли остаются отдельными предложениями. Не добавляю
    # разговорные связки вроде «ещё», «поэтому» или «потому что» без
    # установленного отношения между ними.
    return " ".join(f"{part[0].upper() + part[1:] if part else part}."
                    for part in parts)
