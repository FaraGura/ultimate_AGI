"""Структурная связь реплики с открытым вопросом Эхо.

Модуль не распознаёт ответы по словам-маркерам. Он сопоставляет два
синтаксико-семантических представления: что Эхо запросила и что собеседник
действительно выразил. Недостаточное совпадение остаётся неопределённым.
"""
from typing import Dict, Optional
import re

_TAG = re.compile(r"^\s*\[[^\]]{1,20}\]\s*")

def _strip_tag(text: str) -> str:
    return _TAG.sub("", text or "").strip()


class DiscourseRelation:
    def __init__(self, parser):
        self.parser = parser

    @staticmethod
    def _anchors(frame) -> set:
        if frame is None:
            return set()
        values = set()
        for name in ("subj", "obj", "nominal", "wh_target", "experiencer"):
            ref = getattr(frame, name, None)
            lemma = getattr(ref, "lemma", "") if ref is not None else ""
            if lemma:
                values.add(str(lemma).casefold())
        for item in getattr(frame, "adjuncts", []) or []:
            if len(item) > 3 and item[3] is not None:
                lemma = getattr(item[3], "lemma", "")
                if lemma:
                    values.add(str(lemma).casefold())
        for ref in getattr(frame, "others", []) or []:
            lemma = getattr(ref, "lemma", "")
            if lemma:
                values.add(str(lemma).casefold())
        return values

    @staticmethod
    def _has_content(frame) -> bool:
        return bool(
            getattr(frame, "pred", "")
            or getattr(frame, "nominal", None)
            or getattr(frame, "nominal_properties", [])
            or getattr(frame, "subj", None)
            or getattr(frame, "obj", None)
        )

    def analyze_sleep_answer(self, question_text: str, answer_text: str, evidence) -> Dict:
        """Сопоставляет ответ человека с исходными эпизодами, не оценивая его как истину.

        Результат описывает структурные совпадения и пробелы, а не достоверность.
        """
        answer_parts = [
            part.strip() for part in re.split(
                r"(?<=[.!?])\\s+", _strip_tag(answer_text or "")
            ) if part.strip()
        ]
        answer_frames = [
            self.parser.parse(part) for part in answer_parts
        ]
        answer_frames = [
            frame for frame in answer_frames
            if frame is not None and self._has_content(frame)
        ]
        if not answer_frames:
            return {
                "status": "insufficient_structure",
                "matched_observations": [],
                "matched_concepts": [],
                "unmatched_evidence": [],
            }
        answer_anchors = set().union(
            *(self._anchors(frame) for frame in answer_frames)
        )
        answer_predicates = {
            str(getattr(frame, "pred", "") or "").casefold()
            for frame in answer_frames
            if getattr(frame, "pred", "")
        }
        matched = []
        unmatched = []
        target_groups = {}
        for item in evidence or []:
            if not isinstance(item, dict):
                continue
            observation_id = item.get("observation_id")
            source_text = str(item.get("source_text") or "")
            object_text = str(item.get("object") or "")
            source_frame = self.parser.parse(source_text) if source_text else None
            object_frame = self.parser.parse(object_text) if object_text else None
            source_anchors = self._anchors(source_frame)
            object_anchors = self._anchors(object_frame)
            overlap = answer_anchors & (source_anchors | object_anchors)
            source_predicate = (
                str(getattr(source_frame, "pred", "") or "").casefold()
                if source_frame is not None else ""
            )
            predicate_match = bool(
                source_predicate and source_predicate in answer_predicates
            )
            if overlap or predicate_match:
                matched.append({
                    "observation_id": observation_id,
                    "shared_concepts": sorted(overlap)[:8],
                    "predicate_match": predicate_match,
                })
                target = object_text.strip()
                if target:
                    target_groups.setdefault(target, []).append(observation_id)
            else:
                unmatched.append(observation_id)

        matched_ids = [item["observation_id"] for item in matched
                       if item.get("observation_id") is not None]
        matched_concepts = sorted({
            concept for item in matched for concept in item.get("shared_concepts", [])
        })
        if not matched:
            status = "insufficient_link"
        elif len(target_groups) > 1:
            status = "multiple_contexts"
        else:
            status = "partial_alignment"
        return {
            "status": status,
            "matched_observations": matched_ids,
            "matched_concepts": matched_concepts,
            "unmatched_evidence": [value for value in unmatched if value is not None],
            "target_groups": target_groups,
            "answer_predicates": sorted(answer_predicates),
            "answer_anchors": sorted(answer_anchors)[:12],
            "truth_assessed": False,
        }

    def match(self, previous_echo_reply: str, user_reply: str) -> Optional[Dict]:
        """Возвращает структурную связь; не выводит согласие из короткой частицы."""
        if not previous_echo_reply or not user_reply:
            return None
        previous_text = _strip_tag(previous_echo_reply)
        question_parts = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", previous_text)
            if part.strip().endswith("?")
        ]
        if not question_parts:
            return None
        question = self.parser.parse(question_parts[-1])
        if question.act != "question":
            return None

        answer_parts = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", user_reply)
            if part.strip()
        ]
        answers = [self.parser.parse(part) for part in answer_parts]
        answers = [answer for answer in answers
                   if answer.act != "question" and self._has_content(answer)]
        if not answers:
            return None

        q_anchors = self._anchors(question)
        matches = []
        for answer in answers:
            a_anchors = self._anchors(answer)
            shared = sorted(q_anchors & a_anchors)
            matches.append((answer, shared))

        # Вопрос на истинность требует совпадения предиката и участника.
        # Это позволяет сопоставить содержательный ответ, но не угадать
        # значение однословного «да/нет» без семантического основания.
        if question.wh_role == "truth":
            for answer, shared in matches:
                same_predicate = bool(question.pred and answer.pred == question.pred)
                if same_predicate and shared:
                    return {
                        "relation": "answers_truth_question",
                        "question_predicate": question.pred,
                        "shared_concepts": shared,
                    }
            return None

        # Вопрос с открытым местом ответа связывается с репликой,
        # если в ней присутствует тот же предмет разговора.
        for answer, shared in matches:
            if shared:
                return {
                    "relation": "answers_open_question",
                    "expected_role": question.wh_role,
                    "shared_concepts": shared,
                }

        # У вопросов без выраженного предметного якоря (например,
        # о состоянии или способе действия) остаётся только факт
        # содержательного ответа; уверенность намеренно невысока.
        if not q_anchors and question.wh_role in {"manner", "time", "cause", "purpose"}:
            return {
                "relation": "possible_answer",
                "expected_role": question.wh_role,
                "shared_concepts": [],
            }
        return None
